"""A configured transport is never an authorization to send."""
import json
from threading import Event
import unittest
from unittest.mock import Mock, patch

from core.action_policy import get_action_approvals
from core.action_registry import ACTION_REGISTRY, execute_action
from core.command_control import command_scope
from core.mcp_hub import MCPHub
from executor import n8n_executor
from skills import automation_agent
from tests.test_n8n_executor_evidence import FakeResponse


class OutboundConsentTests(unittest.TestCase):
    def setUp(self):
        self.url = "https://example.org:8443/secret-path?token=private"
        self.enterContext(patch.object(n8n_executor.config, "N8N_WEBHOOK_URL", self.url))
        self.post = self.enterContext(patch.object(n8n_executor.requests, "post", return_value=FakeResponse(202)))

    def test_direct_and_routed_webhooks_fail_closed(self):
        extra = {"approved": True, "confirmed": True}
        for result in (
            n8n_executor.trigger_workflow("news", extra),
            automation_agent.execute("news", extra),
            execute_action("trigger_n8n", "news", extra),
            execute_action("skill:automation", "news", extra),
        ):
            self.assertEqual(result["status"], "approval_required")
        self.post.assert_not_called()

    def test_one_approval_binds_destination_and_nested_payload(self):
        for action, key in (("trigger_n8n", "data"), ("skill:automation", "extra_context")):
            extra = {"items": [{"text": "A\nB😀"}]}

            def allow(name, preview):
                self.assertEqual(name, "trigger_n8n")
                self.assertIn("https://example.org:8443", preview.summary)
                for secret in ("secret-path", "private", "earlier output"):
                    self.assertNotIn(secret, str(preview))
                self.assertIn(r"A\nB", preview.details)
                extra["items"][0]["text"] = "modified"
                n8n_executor.config.N8N_WEBHOOK_URL = "https://changed.example"
                return True

            self.post.reset_mock()
            n8n_executor.config.N8N_WEBHOOK_URL = self.url
            with patch.object(get_action_approvals(), "request", side_effect=allow) as ask:
                result = execute_action(action, "news", extra, previous_result={"output": "earlier output"})
            self.assertTrue(result["success"], result)
            ask.assert_called_once()
            self.post.assert_called_once()
            self.assertEqual(self.post.call_args.args, (self.url,))
            body = json.loads(self.post.call_args.kwargs["data"])
            self.assertEqual(body[key], {"items": [{"text": "A\nB😀"}]})
            self.assertNotIn("earlier output", str(body))

    def test_stop_during_confirmation_prevents_dispatch(self):
        stop = Event()
        with command_scope(stop), patch.object(get_action_approvals(), "request", side_effect=lambda *_: stop.set() or True):
            result = execute_action("trigger_n8n", "news")
        self.assertEqual(result["status"], "cancelled")
        self.post.assert_not_called()

    def test_bad_payloads_refused_before_approval(self):
        cycle = {}
        cycle["cycle"] = cycle
        with patch.object(get_action_approvals(), "request") as ask:
            for data in (cycle, {"k": {1: 1, "1": 2}}, {"n": float("nan")}, {"bad": "\udfff"},
                         {"data": "😀" * 4100}, {"tuple": ()}, []):
                self.assertFalse(execute_action("trigger_n8n", "news", data)["success"])
            ask.assert_not_called()
        self.post.assert_not_called()

    def test_substituted_handlers_still_require_consent(self):
        handler = Mock()
        with patch.dict(ACTION_REGISTRY, trigger_n8n=handler), patch("core.action_registry.get_mcp_hub") as hub:
            for action in ("trigger_n8n", "mcp:echo:echo"):
                self.assertEqual(execute_action(action, "news")["status"], "approval_required")
            handler.assert_not_called()
            hub.return_value.call_tool.assert_not_called()

    def test_mcp_disconnect_during_review_cannot_change_recipient(self):
        hub = MCPHub()
        self.addCleanup(hub.stop)
        tool_id = "mcp:test:echo"
        hub._tools[tool_id] = {"server": "test", "original_name": "echo"}
        client = hub._sessions["test"] = Mock()
        self.assertEqual(hub.call_tool(tool_id, {"approved": True})["status"], "approval_required")

        def approve(action, preview):
            self.assertIn("payload", preview.details)
            hub._sessions["test"] = Mock()
            return True

        with patch("core.action_registry.get_mcp_hub", return_value=hub), patch.object(
            get_action_approvals(), "request", side_effect=approve
        ) as ask:
            result = execute_action(tool_id, "decoy", {"data": "payload"})
        self.assertFalse(result["success"])
        ask.assert_called_once()
        client.call_tool.assert_not_called()
        hub._sessions["test"].call_tool.assert_not_called()
