"""n8n acknowledgment != downstream workflow completion."""
import json
import unittest
from unittest.mock import patch

from executor import n8n_executor as transport
from tests.test_n8n_executor_evidence import FakeResponse

from skills import automation_agent as agent


class WebhookEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))

    def test_explicit_rejection_overrides_http_success(self):
        with (
            patch.object(transport.config, "N8N_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(transport.requests, "post", return_value=FakeResponse(200, {"success": False})),
        ):
            result = agent.execute("turn on lights")
        self.assertEqual(result["status"], "workflow_rejected")

    def test_unconfigured_webhook_never_claims_success(self):
        with patch.object(transport.config, "N8N_WEBHOOK_URL", ""):
            with patch.object(transport.requests, "post") as post:
                result = agent.execute("turn on bedroom lights")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "not_configured")
        post.assert_not_called()

    def test_https_acknowledgment_does_not_claim_device_worked(self):
        with (
            patch.object(transport.config, "N8N_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(transport.requests, "post", return_value=FakeResponse(202)) as post,
        ):
            result = agent.execute("turn on lights", {"room": "bedroom"})
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "webhook_accepted")
        self.assertIn("NOT independently verified", result["message"])
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs["timeout"], (3, 10))
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual(json.loads(post.call_args.kwargs["data"])["command"], "turn on lights")

    def test_unsafe_http_and_credential_url_are_refused(self):
        for url in ("http://external.example/webhook", "https://user:pass@example.com/webhook", "ftp://example.com/path"):
            with self.subTest(url=url):
                with (
                    patch.object(transport.config, "N8N_WEBHOOK_URL", url),
                    patch.object(transport.requests, "post") as post,
                ):
                    result = agent.execute("open the garage")
                self.assertFalse(result["success"])
                post.assert_not_called()

    def test_loopback_http_allowed_for_local_n8n(self):
        with (
            patch.object(transport.config, "N8N_WEBHOOK_URL", "http://127.0.0.1:5678/webhook"),
            patch.object(transport.requests, "post", return_value=FakeResponse(200)),
        ):
            self.assertEqual(agent.execute("test")["status"], "webhook_accepted")

    def test_redirect_is_not_followed(self):
        with (
            patch.object(transport.config, "N8N_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(transport.requests, "post", return_value=FakeResponse(302)) as post,
        ):
            result = agent.execute("turn on lights")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "redirect_refused")
        self.assertFalse(post.call_args.kwargs["allow_redirects"])

    def test_network_exception_does_not_claim_success(self):
        with (
            patch.object(transport.config, "N8N_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(transport.requests, "post", side_effect=transport.requests.Timeout),
        ):
            result = agent.execute("turn on lights")
        self.assertEqual(result["status"], "request_failed")
        self.assertFalse(result["success"])

    def test_extra_cannot_be_unbounded_or_non_json(self):
        with (
            patch.object(transport.config, "N8N_WEBHOOK_URL", "https://example.com/webhook"),
            patch.object(transport.requests, "post") as post,
        ):
            for payload in ({"huge": "x" * 20000}, {"not_json": {1, 2}}):
                with self.subTest(payload_type=str(type(payload))):
                    result = agent.execute("test", payload)
                    self.assertFalse(result["success"])
            post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
