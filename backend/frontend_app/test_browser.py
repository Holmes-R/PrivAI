from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
import secrets

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings, tag
from playwright.sync_api import expect, sync_playwright

from document_app.test_support import FakeEmbeddingModel


@tag("browser")
class BrowserFlowTests(StaticLiveServerTestCase):
    def test_session_upload_and_conversation(self):
        marker = '<span data-sample="inventory">sample</span>'
        answer = "**Inventory** " + marker
        password = secrets.token_urlsafe(24)
        user = get_user_model().objects.create_user(
            email="sample@example.test", password=password
        )
        media = self.enterContext(TemporaryDirectory())
        from document_app.tasks import execute
        self.enterContext(patch.object(execute, "apply_async", side_effect=lambda args, **kwargs: execute(*args)))
        self.enterContext(
            override_settings(MEDIA_ROOT=Path(media), GEMINI_API_KEY="", ALLOW_CLOUD_GENERATION=True)
        )
        self.enterContext(
            patch("document_app.vector_store._model", FakeEmbeddingModel())
        )
        collection = MagicMock()
        collection.query.return_value = dict(
            documents=[[marker]], metadatas=[[{"title": marker}]], distances=[[0]]
        )
        self.enterContext(
            patch("document_app.vector_store._client")
        ).get_or_create_collection.return_value = collection
        provider = self.enterContext(patch("document_app.generation.local_generate", return_value=answer))
        cloud = self.enterContext(patch("document_app.generation.cloud_generate"))

        with sync_playwright() as driver:
            browser = driver.chromium.launch()
            page = browser.new_page()
            page.route("https://cdn.jsdelivr.net/**", lambda route: route.abort())
            page.goto(self.live_server_url + "/login/")
            page.locator("#email").fill(user.email)
            page.locator("#password").fill("incorrect")
            page.locator("#loginForm button").click()
            expect(page.locator("#alerts")).to_contain_text("Invalid email or password")
            page.locator("#password").fill(password)
            page.locator("#loginForm button").click()
            page.wait_for_url("**/documents/")
            page.get_by_role("button", name="Upload New").click()
            page.locator("#docTitle").fill(marker)
            page.locator("#docType").select_option("txt")
            page.locator("#docFile").set_input_files(
                {
                    "name": "sample.txt",
                    "mimeType": "text/plain",
                    "buffer": marker.encode(),
                }
            )
            page.locator("#uploadSubmitBtn").click()
            expect(page.locator(".card-title")).to_have_text(marker)
            page.get_by_role("button", name="Replace", exact=True).click()
            page.locator("#docFile").set_input_files(
                {"name": "updated.txt", "mimeType": "text/plain", "buffer": (marker + " revised").encode()}
            )
            with page.expect_response(lambda r: r.request.method == "PATCH") as replacement:
                page.locator("#uploadSubmitBtn").click()
            self.assertEqual(replacement.value.json()["active_revision"], 2)
            # The browser has uploaded the file. Read its ID from the rendered link.
            doc_id = int(page.locator("[data-ask]").get_attribute("href").split("/")[2])
            collection.query.return_value["metadatas"] = [[{"doc_id": doc_id, "revision": 2}]]
            page.locator("[data-ask]").click()
            expect(page.locator("#docTitle")).to_have_text(marker)
            provider.assert_not_called()
            cloud.assert_not_called()
            page.locator("#suggestBtn").click()
            suggestion = page.locator("#suggestionsList button").first
            expect(suggestion).to_have_text(answer)
            suggestion.click()
            for reload in (False, True):
                if reload:
                    page.reload()
                expect(
                    page.locator("#chatHistory .answer-content strong")
                ).to_have_text("Inventory")
                expect(page.locator("#chatHistory .answer-content")).to_contain_text(
                    marker
                )
                expect(page.locator("#chatHistory .chat-card > p")).to_have_text(answer)
                expect(page.locator("[data-sample]")).to_have_count(0)
            page.goto(self.live_server_url + "/ask/")
            page.locator("#question").fill(marker)
            page.locator("#askForm button").click()
            expect(page.locator("#sourcesList strong")).to_have_text(marker)
            expect(page.locator("#sourcesList p")).to_have_text(marker)
            expect(page.locator("[data-sample]")).to_have_count(0)
            for status, message in [
                (403, "Permission denied"),
                (401, "session has expired"),
                (400, marker),
                (None, "Network error"),
            ]:
                with self.subTest(status=status):

                    def respond(route):
                        if status is None:
                            route.abort()
                        else:
                            route.fulfill(status=status, json={"detail": marker})

                    page.route("**/api/documents/ask/", respond)
                    page.locator("#askForm button").click()
                    expect(page.locator("#alerts .alert").last).to_contain_text(message)
                    expect(page.locator("[data-sample]")).to_have_count(0)
                    page.unroute("**/api/documents/ask/", respond)
            self.assertEqual(page.evaluate("localStorage.length"), 0)
            page.locator("#logoutBtn").click()
            page.wait_for_url(self.live_server_url + "/")
            page.goto(self.live_server_url + "/documents/")
            expect(page.locator("#loginForm")).to_be_visible()
            self.assertEqual(provider.call_count, 3)
            cloud.assert_not_called()
            browser.close()
