import secrets
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponseRedirect
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from document_app.test_support import DocumentAPIFixture
from feedback_app.models import QualityReport
from .models import Membership, OIDCIdentity, UserProfile, Workspace


class WorkspaceFlowTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        self.owner = Client()
        self.owner.force_login(self.alice)
        self.member = Client()
        self.member.force_login(self.bob)
        self.url = reverse("workspaces")
        self.owner.post(self.url, {"action": "create", "name": "Pilot"})
        self.team = Workspace.objects.get(name="Pilot")
        invitation = self.manage("invite", email=self.bob.email, role="viewer").context[
            "invitation"
        ]
        self.assertEqual(
            self.owner.post(
                self.url, {"action": "accept", "token": invitation}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.member.post(
                self.url, {"action": "accept", "token": invitation}
            ).status_code,
            302,
        )
        self.assertEqual(
            self.member.post(
                self.url, {"action": "accept", "token": invitation}
            ).status_code,
            400,
        )
        self.membership = Membership.objects.get(workspace=self.team, user=self.bob)
        self.file = self.client.post(
            reverse("document-list-create"),
            {
                "workspace": self.team.pk,
                "title": "Pilot procedure",
                "file_type": "txt",
                "file": SimpleUploadedFile("pilot.txt", b"Amber procedure."),
            },
        ).data
        self.doc_id = self.file["id"]
        self.assertEqual(self.file["workspace"], self.team.pk)
        self.client.force_authenticate(self.bob)

    def manage(self, action, **data):
        return self.owner.post(
            self.url, {"action": action, "workspace": self.team.pk, **data}
        )

    def store(self, doc_id, text):
        store = MagicMock()
        meta = {"doc_id": doc_id, "revision": 1}
        store.query.return_value = {
            "documents": [[text]],
            "metadatas": [[meta]],
            "distances": [[0]],
            "ids": [[f"passage-{doc_id}"]],
        }
        store.get.return_value = {
            "documents": [text],
            "metadatas": [meta],
            "ids": [f"passage-{doc_id}"],
        }
        return store

    @override_settings(
        ALLOW_CLOUD_GENERATION=True,
        GEMINI_MODEL="synthetic",
        GEMINI_API_KEY="synthetic",
    )
    def test_retrieval_policy_feedback_and_revocation(self):
        stores = {
            self.alice.pk: self.store(self.doc_id, "Amber procedure."),
            self.bob.pk: self.store(self.bob_doc.pk, "Violet inventory."),
        }
        self.enterContext(
            patch(
                "document_app.retrieval.get_user_collection",
                side_effect=stores.__getitem__,
            )
        )
        self.enterContext(
            patch(
                "document_app.views.get_user_collection", side_effect=stores.__getitem__
            )
        )

        def search():
            return self.client.post(reverse("search"), {"query": "Sample?"}).data[
                "results"
            ]

        self.assertEqual(
            {r["document_id"] for r in search()}, {self.doc_id, self.bob_doc.pk}
        )
        cloud = self.enterContext(patch("document_app.generation.cloud_generate"))
        response = self.client.post(
            "/api/documents/ask/", {"question": "Sample?", "mode": "cloud"}
        )
        self.assertEqual(response.status_code, 403)
        cloud.assert_not_called()
        global_answer = self.client.post(
            "/api/documents/ask/", {"question": "Sample?"}
        ).data
        ref = next(
            source
            for source in global_answer["sources"]
            if source["document_id"] == self.doc_id
        )
        self.assertEqual(
            self.client.post(
                global_answer["report_url"],
                {
                    "chunk_id": ref["chunk_id"],
                    "reason": "Check shared step",
                },
            ).status_code,
            201,
        )

        detail = reverse("document-detail", args=[self.doc_id])
        retry = reverse("ingestion-job", args=[self.doc_id, 1])
        self.assertEqual(
            self.client.patch(detail, {"title": "Updated"}).status_code, 403
        )
        self.assertEqual(self.client.post(retry).status_code, 403)
        self.manage("role", member=self.membership.pk, role="editor")
        self.assertEqual(
            self.client.patch(detail, {"title": "Updated"}).status_code, 200
        )
        self.assertEqual(self.client.post(retry).status_code, 409)

        ask = self.client.post(
            "/api/documents/ask/", {"question": "Sample?", "document_id": self.doc_id}
        )
        self.assertEqual(ask.status_code, 200)
        history = reverse("chat-history") + f"?document_id={self.doc_id}"
        row = self.client.get(history).data["results"][0]
        source = row["sources"][0]
        self.assertEqual(
            self.client.get(source["open_url"]).data["excerpt"], "Amber procedure."
        )
        report = reverse("report-answer", args=[row["id"]])
        self.assertEqual(
            self.client.post(
                report, {"reason": "Check procedure", "chunk_id": source["chunk_id"]}
            ).status_code,
            201,
        )
        saved = QualityReport.objects.get(history_id=row["id"])
        self.assertEqual((saved.history_id, saved.revision), (row["id"], 1))
        self.assertContains(self.owner.get(self.url), "Check procedure")
        self.assertNotContains(self.member.get(self.url), "Check procedure")
        self.owner.post(reverse("resolve-report", args=[saved.pk]))
        saved.refresh_from_db()
        self.assertTrue(saved.resolved)
        summary = reverse("document-summarize", args=[self.doc_id])
        self.assertEqual(self.client.post(summary).status_code, 200)
        self.manage("remove", member=self.membership.pk)
        self.assertEqual(
            self.client.post(
                global_answer["report_url"],
                {
                    "chunk_id": ref["chunk_id"],
                    "reason": "Check shared step",
                },
            ).status_code,
            404,
        )
        self.assertEqual(self.client.get(history).data["count"], 0)
        self.assertEqual([r["document_id"] for r in search()], [self.bob_doc.pk])
        for url in [
            detail,
            retry,
            source["open_url"],
            self.file["file"],
            reverse("document-preview", args=[self.doc_id]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 404)
        for url in [summary, report, retry]:
            self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(
            self.member.get(reverse("document-ask", args=[self.doc_id])).status_code,
            404,
        )


@override_settings(OIDC_ISSUER="https://id.example.test", OIDC_CLIENT_ID="pilot")
class CompanyLoginTests(TestCase):
    def test_link_requires_existing_session_password_and_verified_subject(self):
        password = secrets.token_urlsafe()
        user = UserProfile.objects.create_user(
            email="pilot@example.test", password=password
        )
        client = self.enterContext(patch("auth_app.oidc.provider")).return_value
        self.enterContext(patch("auth_app.oidc.valid_metadata", return_value=True))
        client.authorize_redirect.return_value = HttpResponseRedirect(
            "/synthetic-provider/"
        )
        claims = {
            "iss": "https://id.example.test",
            "sub": "pilot-1",
            "email": user.email,
            "email_verified": True,
        }
        client.authorize_access_token.return_value = {
            "id_token": secrets.token_urlsafe(),
            "userinfo": claims,
        }
        start = reverse("company-start")

        def finish():
            claims["nonce"] = self.client.session["company_flow"][2]
            return self.client.get(
                reverse("company-callback"),
                {"state": self.client.session["company_flow"][0]},
            )

        self.client.post(start)
        self.assertEqual(finish().status_code, 403)
        self.client.force_login(user)
        self.assertEqual(self.client.post(start).status_code, 403)
        self.client.post(start, {"password": password})
        self.assertEqual(finish().status_code, 302)
        self.assertEqual(OIDCIdentity.objects.get().user_id, user.pk)
        self.client.logout()
        claims["email"] = "changed@example.test"
        self.client.post(start)
        self.assertEqual(finish().status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_signed_code_flow_and_wrong_audience(self):
        import json
        import time
        from urllib.parse import parse_qs, urlsplit

        import jwt
        import requests
        from cryptography.hazmat.primitives.asymmetric import rsa

        issuer = "https://id.example.test"
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        jwk.update(kid="test", alg="RS256", use="sig")
        metadata = {
            "issuer": issuer,
            "authorization_endpoint": issuer + "/authorize",
            "token_endpoint": issuer + "/token",
            "jwks_uri": issuer + "/keys",
            "id_token_signing_alg_values_supported": ["RS256"],
        }
        audience = "another-client"
        nonce = ""

        def exchange(session, request, **kwargs):
            if request.url == issuer + "/token":
                self.assertIn("code_verifier", parse_qs(request.body))
                now = int(time.time())
                signed = jwt.encode(
                    {
                        "iss": issuer,
                        "aud": audience,
                        "sub": "sample",
                        "iat": now,
                        "exp": now + 120,
                        "nonce": nonce,
                        "email_verified": True,
                        "email": "new@example.test",
                    },
                    key,
                    algorithm="RS256",
                    headers={"kid": "test"},
                )
                payload = {
                    "id_token": signed,
                    "access_token": secrets.token_urlsafe(),
                    "token_type": "Bearer",
                }
            elif request.url == issuer + "/keys":
                payload = {"keys": [jwk]}
            else:
                self.assertEqual(
                    request.url, issuer + "/.well-known/openid-configuration"
                )
                payload = metadata
            response = requests.Response()
            response.status_code = 200
            response._content = json.dumps(payload).encode()
            response.request = request
            return response

        with (
            override_settings(
                OIDC_CLIENT_SECRET=secrets.token_urlsafe(),
                OIDC_REDIRECT_URI="https://app.example.test/auth/company/callback/",
            ),
            patch.object(requests.Session, "send", exchange),
        ):
            for valid in (False, True):
                if valid:
                    audience = "pilot"
                start = self.client.post(reverse("company-start"))
                params = parse_qs(urlsplit(start.url).query)
                self.assertEqual(params["code_challenge_method"], ["S256"])
                nonce = params["nonce"][0]
                result = self.client.get(
                    reverse("company-callback"),
                    {"state": params["state"][0], "code": secrets.token_urlsafe()},
                )
                self.assertEqual(result.status_code, 302 if valid else 400)
                self.assertEqual(OIDCIdentity.objects.exists(), valid)
