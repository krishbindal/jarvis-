"""Exercise the text provider adapters and the application status boundary."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from google.genai import types

from brain.ai_engine import QueryStatus, query_ai
from brain.providers.gemini import GeminiProvider
from brain.providers.groq import GroqProvider
from brain.providers.ollama import OllamaProvider
from core.app import JarvisApp


class ChatProviderResponseTests(unittest.TestCase):
    def setUp(self):
        self.fallback = Mock()
        self.fallback.query.return_value = "second provider answer"

    def use(self, *providers):
        return patch("brain.providers.registry.get_providers", return_value=list(providers))

    def test_empty_or_nontext_provider_result_advances_once(self):
        for empty in (None, "  ", {}, []):
            with self.subTest(empty=empty):
                first = Mock()
                first.query.return_value = empty
                self.fallback.reset_mock()
                with self.use(first, self.fallback):
                    self.assertEqual(query_ai("question"), "second provider answer")
                self.fallback.query.assert_called_once()

    def test_exhausted_providers_and_quoted_status_text(self):
        empty = Mock()
        empty.query.return_value = ""
        with self.use(empty):
            self.assertEqual(query_ai("question"), QueryStatus.UNAVAILABLE)
            self.assertEqual(JarvisApp._answer_conversation("question")["status"], "unavailable")
        text = f'“{QueryStatus.UNAVAILABLE}” means the service did not supply an answer. AI is currently unavailable.'
        empty.query.return_value = text
        with self.use(empty):
            result = JarvisApp._answer_conversation("Explain the status message")
        self.assertEqual(result["status"], "ai_answer_unverified")
        self.assertIn(text, result["message"])

    def test_model_can_quote_exact_status_without_signalling_failure(self):
        provider = Mock()
        with self.use(provider):
            for status in QueryStatus:
                provider.query.return_value = str(status)
                result = JarvisApp._answer_conversation("Repeat the supplied phrase")
                self.assertEqual(result["status"], "ai_answer_unverified")

    def test_groq_truncation_retries_but_explicit_filter_stops(self):
        client = Mock()
        choice = SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="partial"))
        client.chat.completions.create.return_value.choices = [choice]
        with (
            patch("brain.providers.groq.GROQ_API_KEY", "fixture-key"),
            patch("brain.providers.groq.Groq", return_value=client),
            self.use(GroqProvider(), self.fallback),
        ):
            self.assertEqual(query_ai("question"), "second provider answer")
            self.fallback.reset_mock()
            choice.finish_reason = "content_filter"
            self.assertEqual(JarvisApp._answer_conversation("question")["status"], "withheld")
            self.fallback.query.assert_not_called()

    def test_gemini_withheld_prompt_and_candidate_stop_the_chain(self):
        provider = GeminiProvider()
        responses = [
            types.GenerateContentResponse(prompt_feedback={"block_reason": "SAFETY"}),
            types.GenerateContentResponse(candidates=[{"finish_reason": "RECITATION"}]),
        ]
        with patch.object(provider, "is_available", return_value=True), self.use(provider, self.fallback):
            for response in responses:
                with patch("brain.providers.gemini.generate_content", return_value=response):
                    self.assertEqual(query_ai("question"), QueryStatus.WITHHELD)
            self.fallback.query.assert_not_called()

    def test_ollama_partial_output_is_not_an_answer(self):
        provider = OllamaProvider()
        response = Mock(status_code=200)
        with (
            patch.object(provider, "is_available", return_value=True),
            patch("brain.providers.ollama.requests.post", return_value=response),
            self.use(provider, self.fallback),
        ):
            for finish in ({"done": False}, {"done": True, "done_reason": "length"}):
                response.json.return_value = {"message": {"content": "partial"}, **finish}
                self.assertEqual(query_ai("question"), "second provider answer")
            response.json.return_value = {"message": {"content": "complete"}, "done": True, "done_reason": "stop"}
            self.assertEqual(query_ai("question"), "complete")
        self.assertEqual(self.fallback.query.call_count, 2)
