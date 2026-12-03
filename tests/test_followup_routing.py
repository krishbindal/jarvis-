"""Route follow-ups against observed results without invoking desktop tools."""
import unittest
from unittest.mock import Mock, patch

from core.app import JarvisApp
from core.command_parser import session
from core.command_router import route_command
from core.context_state import ContextState
from utils.events import EventBus


class FollowupRoutingTests(unittest.TestCase):
    def setUp(self):
        self.context = ContextState()
        session.clear()
        self.addCleanup(session.clear)

    def test_preview_does_not_change_session_or_select_a_close_target(self):
        route_command("open github in chrome")
        self.assertEqual(session.history, [])
        self.assertEqual(route_command("close it")["action"], "clarify")

    def test_cached_followup_uses_current_context_after_failure_switch_and_reset(self):
        for app, outcome, expected in [
            ("chrome", {"success": True}, "chrome"),
            ("firefox", {"success": False}, "chrome"),
            ("edge", {"success": True}, "msedge"),
        ]:
            self.context.update_after_action("open_app", app, {}, outcome)
            self.assertEqual(route_command("close it", context=self.context)["target"], expected)
        self.context.update_after_action("kill_process", "msedge", {}, {"success": True})
        self.assertEqual(route_command("close it", context=self.context)["action"], "clarify")

    def test_default_browser_fallback_does_not_select_requested_browser_for_close(self):
        self.context.update_after_action("open_dynamic", "https://example.org", {"app": "chrome"},
                                         {"success": True, "app_used": None})
        self.assertIsNone(self.context.current_app)
        self.assertEqual(self.context.current_url, "https://example.org")
        self.assertEqual(route_command("close it", context=self.context)["action"], "clarify")

    def test_app_worker_asks_for_missing_target_without_automation(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = self.context
        app._events = EventBus()
        app._interactions = Mock()
        results = []
        app._events.subscribe("command_result", results.append)
        with (
            patch.object(app, "_run_automation_flow") as automation,
            patch("core.app.execute_action") as execute,
            patch("core.app.save_interaction"),
            patch("core.app.learn_from_interaction"),
        ):
            app._process_command_threaded({"text": "open that one"})
        self.assertEqual(results[-1]["status"], "clarification_required")
        automation.assert_not_called()
        execute.assert_not_called()

    def test_compound_followup_uses_actual_launch_handler(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = self.context
        app._events = EventBus()
        app._db = Mock()
        app._interactions = Mock()
        results = []
        app._events.subscribe("command_result", results.append)
        self.context.update_after_action("open_app", "chrome", {}, {"success": True})
        with (
            patch.object(app, "_run_automation_flow") as automation,
            patch("core.app.execute_action", side_effect=[
                {"success": True, "app_used": "notepad"}, {"success": True},
            ]) as execute,
            patch("core.app.save_interaction"),
            patch("core.app.learn_from_interaction"),
        ):
            app._process_command_threaded({"text": "open editor and then close it"})
        self.assertTrue(results[-1]["success"], results)
        self.assertEqual(execute.call_args.args[:2], ("kill_process", "notepad"))
        self.assertIsNone(self.context.current_app)
        automation.assert_not_called()
