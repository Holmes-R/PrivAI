"""Central document authorization and workspace-scoped retrieval helpers."""

from __future__ import annotations


from auth_app.models import Workspace
from auth_app.workspaces import (
    can_edit,
    effective_cloud_allowed,
    role_for,
)

from .models import Document


def accessible_documents(user):
    """Every document in a workspace where the user currently has a role."""
    return Document.objects.filter(workspace__memberships__user=user)


def accessible_document(user, pk):
    return accessible_documents(user).filter(pk=pk).first()


def can_edit_document(user, doc) -> bool:
    return can_edit(user, doc.workspace)


def document_role(user, doc) -> str | None:
    return role_for(user, doc.workspace)


def active_documents(user, document_id=None):
    """Authorized active revisions, including the vector collection owner."""
    documents = accessible_documents(user).filter(active_revision__isnull=False)
    if document_id is not None:
        documents = documents.filter(pk=document_id)
    return {
        pk: (revision, title, owner_id)
        for pk, revision, title, owner_id in documents.values_list(
            "pk",
            "active_revision",
            "title",
            "user_id",
        )
    }


def document_still_current(user, doc, revision):
    """Re-check current access and the readable revision after a cache lookup."""
    current = (
        accessible_documents(user)
        .filter(pk=doc.pk)
        .only("pk", "active_revision", "revision")
        .first()
    )
    return (
        current is not None
        and (
            current.active_revision
            if current.active_revision is not None
            else current.revision
        )
        == revision
    )


def documents_still_current(user, docs):
    ids = [doc.pk for doc in docs]
    current = {
        row.pk: (
            row.active_revision if row.active_revision is not None else row.revision
        )
        for row in accessible_documents(user)
        .filter(pk__in=ids)
        .only("pk", "active_revision", "revision")
    }
    return all(
        current.get(doc.pk)
        == (doc.active_revision if doc.active_revision is not None else doc.revision)
        for doc in docs
    )


def cloud_allowed_for_documents(docs) -> bool:
    docs = list(docs)
    workspace_ids = {doc.workspace_id for doc in docs}
    workspaces = list(Workspace.objects.filter(pk__in=workspace_ids))
    return effective_cloud_allowed(workspaces)


def sources_allow_cloud(user, sources):
    """Refresh permissions for precisely the revisions about to leave this worker."""
    from django.db import connections

    try:
        expected = {(source["document_id"], source["revision"]) for source in sources}
        allowed = (
            accessible_documents(user)
            .filter(
                pk__in=[pk for pk, revision in expected],
                workspace__cloud_generation_allowed=True,
            )
            .values_list("pk", "active_revision")
        )
        return bool(expected) and expected == set(allowed)
    finally:
        connections["default"].close()
