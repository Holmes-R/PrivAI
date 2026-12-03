"""Synthetic search, upload and connector-update workload."""

from pathlib import Path
from contextlib import ExitStack
from math import ceil
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from auth_app.models import Membership, OIDCIdentity, Workspace
from document_app import vector_store
from document_app.evaluation.embedding import HashingEmbedder, SimpleTokenizer
from document_app.models import SharePointLibrary
from document_app.sharepoint import sync_page


class EmbeddingModel(HashingEmbedder):
    tokenizer = SimpleTokenizer()
    max_seq_length = 256


def p95(values):
    ordered = sorted(values)
    return ordered[ceil(0.95 * len(ordered)) - 1]


class Command(BaseCommand):
    help = "Measure synthetic search, upload and SharePoint update operations."

    def add_arguments(self, parser):
        parser.add_argument("--iterations", type=int, default=10)

    def handle(self, iterations=10, **options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required.")
        if not 1 <= iterations <= 100:
            raise CommandError("Use 1–100 iterations.")
        user = get_user_model().objects.create_user(
            email=f"mixed-{uuid4().hex}@example.test", is_staff=True
        )
        durations = {
            "search_ms": [],
            "upload_ack_ms": [],
            "indexing_ms": [],
            "connector_update_ms": [],
        }
        with TemporaryDirectory() as directory, ExitStack() as cleanup:
            cleanup.callback(user.delete)
            directory = Path(directory)
            drive = f"synthetic-{uuid4().hex}"
            client = APIClient()
            client.force_authenticate(user)
            workspace = Workspace.objects.create(name="Synthetic pilot", owner=user)
            Membership.objects.create(user=user, workspace=workspace, role="owner")
            library = SharePointLibrary.objects.create(
                workspace=workspace,
                administrator=user,
                tenant_id=uuid4(),
                drive_id=drive,
            )
            identity = OIDCIdentity.objects.create(
                user=user,
                issuer="https://login.microsoftonline.com/synthetic/v2.0",
                subject="synthetic",
                entra_oid=uuid4(),
            )
            from document_app.tasks import execute
            import chromadb

            pending_jobs = []

            def run_pending():
                while pending_jobs:
                    start = perf_counter()
                    execute(pending_jobs.pop(0))
                    durations["indexing_ms"].append((perf_counter() - start) * 1000)

            collection_client = chromadb.PersistentClient(
                path=str(directory / "chroma")
            )
            with (
                override_settings(
                    MEDIA_ROOT=directory / "media",
                    CHROMA_HOST="",
                    ALLOWED_HOSTS=["testserver"],
                    SECURE_SSL_REDIRECT=False,
                    SEARCH_MODE="hybrid",
                    SHAREPOINT_DRIVE_ID=drive,
                    SHAREPOINT_TENANT_ID=str(library.tenant_id),
                    OIDC_ISSUER=f"https://login.microsoftonline.com/{library.tenant_id}/v2.0",
                ),
                patch.object(vector_store, "_model", EmbeddingModel()),
                patch.object(vector_store, "_client", collection_client),
                patch.object(
                    execute,
                    "apply_async",
                    side_effect=lambda args, **kwargs: pending_jobs.append(args[0]),
                ),
                patch("document_app.sharepoint.Graph") as graph_class,
            ):
                identity.issuer = (
                    f"https://login.microsoftonline.com/{library.tenant_id}/v2.0"
                )
                identity.save(update_fields=["issuer"])
                graph = graph_class.return_value
                graph.delta.side_effect = lambda cursor: (
                    [{"id": "synthetic-item"}],
                    "synthetic-cursor",
                    False,
                )
                graph.readers.return_value = {identity.entra_oid}
                graph.download.side_effect = (
                    lambda meta: f"Procedure revision {meta['eTag']}.".encode()
                )
                for index in range(iterations):
                    start = perf_counter()
                    client.post(
                        reverse("search"), {"query": "procedure"}, format="json"
                    )
                    durations["search_ms"].append((perf_counter() - start) * 1000)
                    start = perf_counter()
                    response = client.post(
                        reverse("document-list-create"),
                        {
                            "workspace": workspace.pk,
                            "title": f"Synthetic upload {index}",
                            "file_type": "txt",
                            "file": SimpleUploadedFile(
                                f"sample-{index}.txt", b"Synthetic procedure."
                            ),
                        },
                        format="multipart",
                    )
                    if response.status_code != 201:
                        raise CommandError("Synthetic upload failed.")
                    durations["upload_ack_ms"].append((perf_counter() - start) * 1000)
                    run_pending()
                    graph.metadata.return_value = {
                        "id": "synthetic-item",
                        "file": {},
                        "name": "Procedure.txt",
                        "parentReference": {"driveId": drive, "id": "root"},
                        "eTag": str(index),
                        "@microsoft.graph.downloadUrl": "https://synthetic.sharepoint.com/file",
                    }
                    SharePointLibrary.objects.filter(pk=library.pk).update(
                        next_run=timezone.now()
                    )
                    start = perf_counter()
                    sync_page(library.pk)
                    library.refresh_from_db()
                    if library.state != "ready":
                        raise CommandError("Synthetic connector update failed.")
                    durations["connector_update_ms"].append(
                        (perf_counter() - start) * 1000
                    )
                    run_pending()
        rows = {name: round(p95(values), 2) for name, values in durations.items()}
        self.stdout.write(
            str(
                {
                    "iterations": iterations,
                    "p95": rows,
                    "largest_p95": max(rows, key=rows.get),
                }
            )
        )
