"""Replayable drive delta consumption and independent, expiring ACL snapshots."""

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone

from auth_app.workspaces import can_manage
from .lifecycle import submit
from .models import Document, SharePointGrant, SharePointItem, SharePointLibrary
from .sharepoint_graph import CursorExpired, Graph, ItemGone, SyncFailure


class Superseded(Exception):
    pass


def locked(library):
    row = (
        SharePointLibrary.objects.select_for_update()
        .filter(pk=library.pk, claim=library.claim)
        .first()
    )
    if row is None:
        raise Superseded()
    if (
        not row.administrator.is_active
        or not row.administrator.is_staff
        or not can_manage(row.administrator, row.workspace)
    ):
        raise SyncFailure(
            "A current workspace administrator must resume the connector."
        )
    if str(row.tenant_id) != settings.SHAREPOINT_TENANT_ID:
        raise SyncFailure("Tenant configuration changed.")
    SharePointLibrary.objects.filter(pk=row.pk).update(
        next_run=timezone.now() + timedelta(minutes=5)
    )
    return row


def replace_grants(item, readers, checked):
    item.grants.all().delete()
    SharePointGrant.objects.bulk_create(
        [SharePointGrant(item=item, object_id=oid) for oid in readers]
    )
    item.acl_checked = checked
    item.save(update_fields=["acl_checked"])


def remove(library, item_id):
    with transaction.atomic():
        locked(library)
        library.items.filter(item_id=item_id).delete()


def import_item(library, graph, event):
    item_id = event["id"]
    if "deleted" in event:
        remove(library, item_id)
        return
    if "folder" in event or "root" in event:
        return
    try:
        meta = graph.metadata(item_id)
    except ItemGone:
        remove(library, item_id)
        return
    name = meta["name"]
    kind = Path(name).suffix.lower().lstrip(".")
    if "file" not in meta or "remoteItem" in meta or kind not in {"txt", "pdf", "docx"}:
        remove(library, item_id)
        return
    etag = meta["eTag"]
    existing = library.items.filter(item_id=item_id).first()
    data = None
    if (
        not existing
        or existing.etag != etag
        or not Document.objects.filter(sharepoint_item=existing).exists()
    ):
        data = graph.download(meta)
        if graph.metadata(item_id)["eTag"] != etag:
            raise SyncFailure("File changed during download. Retrying.")
    checked = timezone.now()
    readers = graph.readers(item_id)
    with transaction.atomic():
        locked(library)
        item, _ = SharePointItem.objects.get_or_create(library=library, item_id=item_id)
        doc = Document.objects.filter(sharepoint_item=item).first()
        if data is not None:
            doc = submit(
                library.administrator,
                {
                    "workspace_id": library.workspace_id,
                    "title": name,
                    "file_type": kind,
                    "file": SimpleUploadedFile(name, data),
                },
                doc.pk if doc else None,
                sharepoint_item=item,
            )
        if doc is None:
            raise SyncFailure("Document changed during sync.")
        item.etag = etag
        item.local_revision = doc.revision
        item.parent_id = meta["parentReference"]["id"]
        item.seen = library.scan
        item.save()
        replace_grants(item, readers, checked)


def refresh_permissions(library, graph):
    cutoff = timezone.now() - timedelta(seconds=settings.SHAREPOINT_ACL_SECONDS // 2)
    items = library.items.filter(acl_checked__lt=cutoff).order_by("acl_checked", "pk")[
        :20
    ]
    for item in list(items):
        checked = timezone.now()
        try:
            readers = graph.readers(item.item_id)
        except ItemGone:
            try:
                graph.metadata(item.item_id)
            except ItemGone:
                remove(library, item.item_id)
                continue
            readers = set()
        with transaction.atomic():
            locked(library)
            replace_grants(item, readers, checked)


def sync_page(pk):
    now = timezone.now()
    claim = uuid4()
    # Reclaim after worker death. Every durable mutation verifies this fencing token.
    if not SharePointLibrary.objects.filter(pk=pk, next_run__lte=now).update(
        claim=claim, next_run=now + timedelta(minutes=5), state="syncing", error=""
    ):
        return
    library = SharePointLibrary.objects.get(pk=pk)
    if library.claim != claim:
        return
    claimed = SharePointLibrary.objects.filter(pk=pk, claim=claim)
    try:
        with transaction.atomic():
            locked(library)
            if not library.cursor:
                library.scan = uuid4()
                claimed.update(scan=library.scan)
        graph = Graph(library.drive_id)
        events, cursor, more = graph.delta(library.cursor)
        # Delta can repeat an item. Its last occurrence on the page is authoritative.
        for event in {event["id"]: event for event in events}.values():
            import_item(library, graph, event)
        refresh_permissions(library, graph)
        with transaction.atomic():
            locked(library)
            if not more and library.scan:
                library.items.exclude(seen=library.scan).delete()
            updates = {} if more else {"last_success": timezone.now(), "scan": None}
            claimed.update(
                cursor=cursor,
                claim=None,
                state="queued" if more else "ready",
                next_run=timezone.now() + timedelta(seconds=0 if more else 15),
                **updates,
            )
    except CursorExpired:
        claimed.update(
            cursor="",
            scan=uuid4(),
            claim=None,
            next_run=timezone.now(),
            state="recovering",
        )
    except Superseded:
        return
    except Exception as exc:
        # Provider exceptions can contain bearer credentials, preauthenticated URLs or document text.
        reason = (
            str(exc)
            if type(exc) is SyncFailure
            else "Sync interrupted. Check provider and upload limits."
        )
        claimed.update(
            state="failed",
            error=reason,
            claim=None,
            next_run=timezone.now() + timedelta(seconds=30),
        )


@transaction.atomic
def configure_library(workspace, administrator, retry=False):
    from django.db import IntegrityError
    from uuid import UUID
    from .models import RevisionWork
    from .tasks import retry_revision

    if not (
        administrator.is_staff
        and can_manage(administrator, workspace)
        and not workspace.is_personal
    ):
        raise ValueError("A staff workspace owner is required.")
    tenant = settings.SHAREPOINT_TENANT_ID
    if not (
        settings.SHAREPOINT_DRIVE_ID
        and settings.SHAREPOINT_CLIENT_ID
        and settings.SHAREPOINT_HOST.endswith(".sharepoint.com")
        and settings.OIDC_ISSUER == f"https://login.microsoftonline.com/{tenant}/v2.0"
    ):
        raise ValueError(
            "Configure the selected library and company sign-in on the server."
        )
    try:
        tenant_id = UUID(tenant)
    except ValueError:
        raise ValueError("Invalid tenant configuration.") from None
    if retry:
        library = (
            SharePointLibrary.objects.select_for_update()
            .filter(
                workspace=workspace,
                drive_id=settings.SHAREPOINT_DRIVE_ID,
                tenant_id=tenant_id,
            )
            .first()
        )
        if not library:
            raise ValueError("Selected library configuration does not match.")
        SharePointLibrary.objects.filter(pk=library.pk).update(
            administrator=administrator,
            claim=None,
            state="queued",
            error="",
            next_run=timezone.now(),
        )
        for doc in Document.objects.select_for_update().filter(
            sharepoint_item__library=library, ingestion_status="failed"
        ):
            retry_revision(
                doc,
                RevisionWork.objects.filter(
                    document_id=doc.pk, revision=doc.revision, cleanup=False
                ),
            )
    else:
        try:
            SharePointLibrary.objects.create(
                workspace=workspace,
                administrator=administrator,
                tenant_id=tenant_id,
                drive_id=settings.SHAREPOINT_DRIVE_ID,
            )
        except IntegrityError:
            raise ValueError("Library or workspace already connected.") from None
