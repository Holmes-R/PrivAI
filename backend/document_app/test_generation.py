from types import SimpleNamespace
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings

from feedback_app.models import ChatHistory
from . import generation
from .test_support import DocumentAPIFixture


class GenerationAPITests(DocumentAPIFixture):
    ask = "/api/documents/ask/"

    def setUp(self):
        super().setUp()
        self.collection = self.enterContext(
            patch("document_app.retrieval.get_user_collection")
        ).return_value
        self.collection.query.return_value = {
            "documents": [["Amber sample."]],
            "metadatas": [[{"title": self.title, "doc_id": self.alice_doc.pk, "revision": 1}]],
            "distances": [[0.0]],
        }
        self.cloud = self.enterContext(patch.object(generation, "cloud_generate"))

    def post(self, url, data):
        return self.client.post(url, data, format="json")

    def endpoints(self):
        doc = f"/api/documents/{self.alice_doc.pk}"
        return [
            (self.ask, {"question": "Which sample?"}, "answer"),
            (
                self.ask,
                {"question": "Which sample?", "document_id": self.alice_doc.pk},
                "answer",
            ),
            (doc + "/summarize/", {}, "summary"),
            (doc + "/suggest/", {}, "questions"),
            ("/api/documents/suggest-global/", {}, "questions"),
        ]

    def test_local_only_every_entry_and_denied_cloud(self):
        for url, params, field in self.endpoints():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)
                response = self.post(url, params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["mode"], "local")
                self.assertEqual(response.data["outcome"], "success")
                self.assertTrue(response.data[field])
                evidence = self.fake_llm.call_args.args[0].evidence
                self.assertIn("Amber sample", evidence)
                self.assertNotIn("Violet sample", evidence)
                denied = self.post(url, dict(params, mode="cloud"))
                self.assertEqual(denied.status_code, 403)
                self.assertEqual(denied.data["outcome"], "policy_denied")
        self.assertEqual(self.fake_llm.call_count, 5)
        self.cloud.assert_not_called()

    def test_malformed_or_foreign_request_never_retrieves(self):
        for payload in [
            [],
            {},
            {"question": "  "},
            {"question": "x" * 2001},
            {"question": 9},
            {"question": ["x"]},
            {"question": "x", "mode": "other"},
            *[{"question": "x", "n_results": n} for n in (0, 11, None, [], True)],
            {"question": "x", "document_id": "invalid"},
        ]:
            self.assertEqual(self.post(self.ask, payload).status_code, 400)
        self.assertEqual(
            self.post(
                self.ask, {"question": "x", "document_id": self.bob_doc.pk}
            ).status_code,
            404,
        )
        for action in ("summarize", "suggest"):
            self.assertEqual(
                self.post(
                    f"/api/documents/{self.bob_doc.pk}/{action}/", {}
                ).status_code,
                404,
            )
        self.collection.query.assert_not_called()
        self.fake_llm.assert_not_called()
        self.cloud.assert_not_called()

    def test_recent_authorized_history_only(self):
        for question in ["oldest", "first", "second", "third"]:
            ChatHistory.objects.create(
                user=self.alice,
                document=self.alice_doc,
                question=question,
                answer="sample",
            )
        ChatHistory.objects.create(
            user=self.bob, document=self.bob_doc, question="foreign", answer="sample"
        )
        params = {
            "question": "Current question?",
            "document_id": self.alice_doc.pk,
            "history": [{"question": "injected", "answer": "sample"}],
        }
        self.assertEqual(self.post(self.ask, params).status_code, 200)
        prompt = self.fake_llm.call_args.args[0]
        self.assertIn(params["question"], prompt.instruction)
        for expected in ("first", "second", "third"):
            self.assertIn(expected, prompt.history)
        for excluded in ("injected", "foreign", "oldest"):
            self.assertNotIn(excluded, prompt.history)
        self.assertEqual(self.post(self.ask, {"question": "Global?"}).status_code, 200)
        self.assertNotIn("Prior conversation", self.fake_llm.call_args.args[0].history)

    @override_settings(ALLOW_CLOUD_GENERATION=True, GEMINI_MODEL="synthetic-model")
    def test_cloud_requires_configuration_and_explicit_request(self):
        params = {"question": "Sample?", "mode": "cloud"}
        missing = self.post(self.ask, params)
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(missing.data["outcome"], "provider_unavailable")
        self.cloud.assert_not_called()
        with override_settings(GEMINI_API_KEY="mock"):
            self.post(self.ask, {"question": "Local?"})
            self.cloud.assert_not_called()
            self.cloud.return_value = "Synthetic response."
            for url, payload, field in self.endpoints():
                response = self.post(url, dict(payload, mode="cloud"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["mode"], "cloud")
                self.assertTrue(response.data[field])

    def test_failures_are_distinct_and_do_not_create_history(self):
        params = {"question": "Sample?", "document_id": self.alice_doc.pk}
        for error, code, outcome in [
            (RuntimeError("synthetic diagnostic"), 503, "provider_unavailable"),
            (TimeoutError(), 504, "timeout"),
        ]:
            self.fake_llm.side_effect = error
            response = self.post(self.ask, params)
            self.assertEqual(response.status_code, code)
            self.assertEqual(response.data["outcome"], outcome)
            self.assertNotContains(response, "synthetic diagnostic", status_code=code)
        self.fake_llm.reset_mock()
        self.collection.query.return_value["documents"] = [[]]
        response = self.post(self.ask, params)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.data["outcome"], "no_evidence")
        self.fake_llm.assert_not_called()
        self.assertFalse(ChatHistory.objects.exists())


@override_settings(
    ALLOW_CLOUD_GENERATION=True, GEMINI_MODEL="synthetic-model", GEMINI_API_KEY="mock"
)
class ProviderTests(SimpleTestCase):
    def prepare(self):
        return generation.GenerationInput("Name the color.", "The sample is amber.")

    @patch("document_app.generation.sleep")
    @patch("document_app.generation.requests.post")
    def test_transient_retry_only_and_configured_model(self, post, sleep):
        ok = Mock(ok=True, is_redirect=False)
        ok.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "Amber"}]}}]
        }
        post.side_effect = [requests.ConnectionError(), ok]
        self.assertEqual(
            generation.generate("cloud", self.prepare, monotonic() + 5)[0], "Amber"
        )
        self.assertEqual(post.call_count, 2)
        self.assertTrue(
            post.call_args.args[0].endswith("/synthetic-model:generateContent")
        )
        self.assertLessEqual(post.call_args.kwargs["timeout"], 5)
        for status, attempts in [(403, 1), (503, 2)]:
            post.reset_mock()
            post.side_effect = None
            post.return_value = Mock(ok=False, status_code=status)
            with self.assertRaises(generation.GenerationError) as error:
                generation.generate("cloud", self.prepare, monotonic() + 5)
            self.assertEqual(error.exception.outcome, "provider_unavailable")
            self.assertEqual(post.call_count, attempts)

    def test_deadline_bounds_slow_retrieval_and_prevents_late_dispatch(self):
        release = Event()
        finished = Event()

        def prepare():
            release.wait(2)
            finished.set()
            return self.prepare()

        with patch.object(generation, "cloud_generate") as cloud:
            try:
                with self.assertRaises(generation.GenerationError) as error:
                    generation.generate("cloud", prepare, monotonic() + 0.05)
                self.assertEqual(error.exception.outcome, "timeout")
                self.assertFalse(finished.is_set())
            finally:
                release.set()
            self.assertTrue(finished.wait(1))
            cloud.assert_not_called()

    def test_local_cache_and_token_budget_preserve_question(self):
        tokenizer = Mock()
        tokenizer.encode.side_effect = lambda text, **kwargs: list(text)
        tokenizer.build_inputs_with_special_tokens.side_effect = lambda ids: ids
        tokenizer.decode.return_value = "Amber"
        model = Mock()
        model.generate.return_value = [[0]]
        transformers = SimpleNamespace(
            AutoTokenizer=Mock(), AutoModelForSeq2SeqLM=Mock()
        )
        transformers.AutoTokenizer.from_pretrained.return_value = tokenizer
        transformers.AutoModelForSeq2SeqLM.from_pretrained.return_value.eval.return_value = model
        from contextlib import nullcontext

        torch = SimpleNamespace(tensor=lambda value: value, inference_mode=nullcontext)
        generation._local_model.cache_clear()
        self.addCleanup(generation._local_model.cache_clear)
        with patch.dict("sys.modules", {"torch": torch, "transformers": transformers}):
            data = generation.GenerationInput("Question ends here?", "amber " * 2000)
            for _ in range(2):
                generation.generate("local", lambda: data, monotonic() + 5)
        transformers.AutoTokenizer.from_pretrained.assert_called_once()
        transformers.AutoModelForSeq2SeqLM.from_pretrained.assert_called_once()
        tokens = model.generate.call_args.args[0][0]
        self.assertLessEqual(len(tokens), 512)
        self.assertTrue("".join(tokens).startswith("Question ends here?"))
        self.assertIn("amber", "".join(tokens))
