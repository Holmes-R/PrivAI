import secrets
from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import Client, SimpleTestCase, override_settings, tag
from django.urls import reverse
from django.utils import timezone

from auth_app.models import Membership, OIDCIdentity, Workspace
from . import vector_store
from .models import Document, RevisionWork, SharePointLibrary
from .sharepoint import sync_page
from .sharepoint_graph import CursorExpired, Graph, SyncFailure
from .test_support import DocumentAPIFixture

TENANT = "d79ba622-ebd6-44ad-a2f5-5ae86cb1fae0"
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"


@override_settings(
    SHAREPOINT_TENANT_ID=TENANT,
    SHAREPOINT_DRIVE_ID="selected",
    SHAREPOINT_HOST="pilot.sharepoint.com",
    SHAREPOINT_CLIENT_ID="pilot",
    OIDC_ISSUER=ISSUER,
)
@tag("integration")
class LibraryTests(DocumentAPIFixture):
    def configure_storage(self, root):
        self.enterContext(override_settings(BASE_DIR=root, CHROMA_HOST=""))
        self.enterContext(patch.object(vector_store, "_client", None))
        self.addCleanup(vector_store._get_client().close)

    def setUp(self):
        super().setUp()
        self.workspace = Workspace.objects.create(name="Operations", owner=self.alice)
        Membership.objects.create(
            workspace=self.workspace, user=self.alice, role="owner"
        )
        Membership.objects.create(
            workspace=self.workspace, user=self.bob, role="editor"
        )
        self.admin = Client()
        self.admin.force_login(self.alice)
        args = {"workspace": self.workspace.pk, "action": "sharepoint-connect"}
        self.assertEqual(self.admin.post(reverse("workspaces"), args).status_code, 403)
        self.alice.is_staff = True
        self.alice.save()
        self.assertEqual(self.admin.post(reverse("workspaces"), args).status_code, 302)
        self.library = SharePointLibrary.objects.get()
        self.oid = uuid4()
        OIDCIdentity.objects.create(
            user=self.bob, issuer=ISSUER, subject="synthetic-sub", entra_oid=self.oid
        )
        self.graph = self.enterContext(
            patch("document_app.sharepoint.Graph")
        ).return_value
        self.events = [{"id": "one"}]
        self.graph.delta.side_effect = lambda cursor: (self.events, "checkpoint", False)
        self.meta = {
            "id": "one",
            "file": {},
            "name": "Sample.txt",
            "parentReference": {"id": "root"},
            "eTag": "1",
        }
        self.graph.metadata.side_effect = lambda pk: dict(self.meta, id=pk)
        self.graph.download.return_value = b"First synthetic procedure."
        self.graph.readers.return_value = {self.oid}
        self.client.force_authenticate(self.bob)

    def run_sync(self):
        SharePointLibrary.objects.update(next_run=timezone.now())
        sync_page(self.library.pk)
        self.library.refresh_from_db()

    def test_changed_revision_move_revocation_cache_and_deletion(self):
        self.run_sync()
        doc = Document.objects.get(sharepoint_item__library=self.library)
        self.assertEqual(doc.active_revision, 1)
        self.meta.update(eTag="2", name="Moved.txt", parentReference={"id": "archive"})
        self.graph.download.return_value = b"Updated synthetic procedure."
        self.run_sync()
        doc.refresh_from_db()
        self.assertEqual(
            (doc.active_revision, doc.sharepoint_item.parent_id, doc.title),
            (2, "archive", "Moved.txt"),
        )
        search = self.client.post(reverse("search"), {"query": "procedure"})
        hit = next(h for h in search.data["results"] if h["document_id"] == doc.pk)
        self.assertEqual(hit["revision"], 2)
        self.assertIn("Updated synthetic procedure", hit["text"])
        self.assertEqual(self.client.get(hit["open_url"]).status_code, 200)
        self.assertEqual(
            self.client.patch(
                reverse("document-detail", args=[doc.pk]), {"title": "change"}
            ).status_code,
            403,
        )
        summary = reverse("document-summarize", args=[doc.pk])
        self.assertEqual(self.client.post(summary).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/documents/ask/",
                {"document_id": doc.pk, "question": "Which procedure?"},
            ).status_code,
            200,
        )
        # Expiry is enforced during reads even when the sync worker is offline.
        self.library.items.update(acl_checked=timezone.now() - timedelta(seconds=301))
        for url in [summary, hit["open_url"]]:
            response = self.client.post(url) if url == summary else self.client.get(url)
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(reverse("chat-history")).data["count"], 0)
        self.events = []
        self.graph.readers.return_value = set()
        self.run_sync()
        self.assertEqual(self.client.get(hit["open_url"]).status_code, 404)
        self.assertFalse(self.library.items.get().grants.exists())
        self.events = [{"id": "one", "deleted": {}}]
        self.run_sync()
        self.assertFalse(Document.objects.filter(pk=doc.pk).exists())

    def test_interrupted_worker_cannot_publish_after_claim_is_replaced(self):
        def interrupted(item_id):
            SharePointLibrary.objects.filter(pk=self.library.pk).update(claim=uuid4())
            return {self.oid}

        self.graph.readers.side_effect = interrupted
        self.run_sync()
        self.assertEqual(self.library.cursor, "")
        self.assertFalse(self.library.items.exists())
        self.graph.readers.side_effect = None
        self.run_sync()
        self.assertEqual(self.library.items.count(), 1)
        self.assertEqual(self.library.state, "ready")

    def test_administrator_has_no_implicit_read_grant(self):
        self.run_sync()
        doc = self.library.items.get().document
        self.client.force_authenticate(self.alice)
        self.assertEqual(self.client.get(reverse("document-detail", args=[doc.pk])).status_code, 404)
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get(reverse("document-detail", args=[doc.pk])).status_code, 200)
        self.graph.readers.return_value = set()
        self.run_sync()
        self.assertEqual(self.client.get(reverse("document-detail", args=[doc.pk])).status_code, 404)

    def test_page_replay_and_invalid_cursor_recovery(self):
        self.events.append({"id": "two"})
        self.graph.download.side_effect = [b"First synthetic.", OSError()]
        self.run_sync()
        first = self.library.items.get().document
        self.assertEqual((self.library.cursor, self.library.state), ("", "failed"))
        self.graph.download.side_effect = None
        self.graph.delta.side_effect = lambda cursor: (self.events, "page-two", True)
        self.run_sync()
        self.assertEqual(self.library.cursor, "page-two")
        self.assertIsNone(self.library.last_success)
        self.assertEqual(self.library.items.count(), 2)
        self.assertEqual(RevisionWork.objects.filter(document_id=first.pk).count(), 1)
        self.graph.delta.side_effect = CursorExpired()
        self.run_sync()
        self.assertEqual(self.library.cursor, "")
        self.graph.delta.side_effect = lambda cursor: ([{"id": "one"}], "fresh", False)
        self.run_sync()
        self.assertEqual(self.library.cursor, "fresh")
        self.assertEqual(
            list(self.library.items.values_list("item_id", flat=True)), ["one"]
        )
        self.assertIsNotNone(self.library.last_success)
        self.assertEqual(self.library.items.get().document.pk, first.pk)
        self.assertEqual(
            self.admin.post(
                reverse("workspaces"),
                {"action": "sharepoint-retry", "workspace": self.workspace.pk},
            ).status_code,
            302,
        )
        self.library.refresh_from_db()
        self.assertEqual((self.library.state, self.library.cursor), ("queued", "fresh"))


@override_settings(SHAREPOINT_TENANT_ID=TENANT, SHAREPOINT_DRIVE_ID="selected")
class TransportTests(SimpleTestCase):
    def test_token_expiry_and_scoped_continuation(self):
        graph = Graph("selected")
        graph.token = secrets.token_urlsafe()
        token = Mock(status_code=200)
        token.json.return_value = {"access_token": secrets.token_urlsafe()}
        ok = Mock(status_code=200)
        ok.json.return_value = {
            "value": [],
            "@odata.deltaLink": graph.root + "/root/delta?next",
        }
        with (
            patch("requests.get", side_effect=[Mock(status_code=401), ok]) as get,
            patch("requests.post", return_value=token) as post,
        ):
            self.assertFalse(graph.delta(graph.root + "/root/delta?old")[2])
            self.assertEqual(post.call_count, 1)
            self.assertEqual(get.call_count, 2)
            with self.assertRaises(SyncFailure):
                graph.get("https://elsewhere.example.test/")
            self.assertEqual(get.call_count, 2)

    def test_permission_pages_only_accept_direct_user(self):
        graph = Graph("selected")
        oid = uuid4()
        direct = {"roles": ["read"], "grantedToV2": {"user": {"id": str(oid)}}}
        other = {"roles": ["read"], "grantedToV2": {"user": {"id": str(uuid4())}}}
        with patch.object(
            graph,
            "get",
            side_effect=[
                {
                    "value": [
                        dict(other, link={}),
                        dict(other, expirationDateTime="expired"),
                    ],
                    "@odata.nextLink": graph.root + "/items/one/permissions?next",
                },
                {
                    "value": [
                        direct,
                        {
                            "roles": ["read"],
                            "grantedToV2": {"group": {"id": str(uuid4())}},
                        },
                    ]
                },
            ],
        ):
            self.assertEqual(graph.readers("one"), {oid})
