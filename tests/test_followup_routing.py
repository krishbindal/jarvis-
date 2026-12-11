"""Route follow-ups against observed results without invoking desktop tools."""
import unittest
from tests.keyboard_fixture import stable_keyboard_focus, fixture_approval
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

    def test_question_can_be_consumed_only_once_by_the_original_channel(self):
        self.context.ask_for_target("close", "voice")
        self.assertIsNone(self.context.take_target_question("autonomy"))
        self.assertEqual(self.context.take_target_question("voice"), "close")
        self.assertIsNone(self.context.take_target_question("voice"))

    def test_expired_or_cleared_question_cannot_bind_a_later_reply(self):
        with patch("core.context_state.time.monotonic", side_effect=[0, 121]):
            self.context.ask_for_target("close", "text")
            self.assertIsNone(self.context.take_target_question("text"))
        self.context.ask_for_target("open", "text")
        self.context.clear()
        self.assertIsNone(self.context.take_target_question("text"))

    def test_delayed_voice_result_cannot_claim_a_replacement_question(self):
        self.context.ask_for_target("open", "voice")
        previous = self.context.voice_question_number()
        self.context.clear()
        self.context.ask_for_target("close", "voice")
        app = JarvisApp.__new__(JarvisApp)
        app._context = self.context
        app._events = EventBus()
        results = []
        app._events.subscribe("command_result", results.append)
        with patch("core.app.execute_action") as executor:
            app._process_command_threaded({"source": "voice", "text": "paint", "voice_reply_to": previous,
                                           "voice_reply_only": True})
        self.assertEqual(results[-1]["status"], "stale_reply")
        executor.assert_not_called()
        self.assertEqual(self.context.take_target_question("voice"), "close")

    def test_short_voice_input_cannot_be_reinterpreted_as_a_new_command(self):
        from core.command_router import target_reply
        for operation in ("open", "close", "type"):
            with self.subTest(operation=operation):
                self.assertEqual(target_reply(operation, "shutdown", answer_only=True)["action"], "clarify")

    def test_voice_capture_does_not_match_text_or_expired_questions(self):
        self.context.ask_for_target("close", "text")
        self.assertIsNone(self.context.voice_question_number())
        with patch("core.context_state.time.monotonic", side_effect=[1, 2, 130]):
            self.context.ask_for_target("open", "voice")
            number = self.context.voice_question_number()
            self.assertIsNotNone(number)
            self.assertIsNone(self.context.take_target_question("voice", number=number))

    def test_corrective_command_replaces_pending_close(self):
        from core.command_router import target_reply
        result = target_reply("close", "Launch Firefox instead")
        self.assertEqual((result["action"], result["target"]), ("open_app", "firefox"))
        self.assertIsNone(target_reply("close", "Cancel"))
        for reply in ("yes", "probably the usual one", "AcmeDraftTool"):
            with self.subTest(reply=reply):
                self.assertEqual(target_reply("close", reply)["action"], "clarify")

    def test_typing_reply_preserves_literal_and_cannot_launch_a_named_app(self):
        from core.command_router import target_reply
        self.assertEqual(target_reply("type", "Paint")["action"], "clarify")
        self.assertIsNone(target_reply("type", "Cancel"))
        self.assertIsNone(target_reply("type", "Open Firefox"))
        result = target_reply("type", '"Open Firefox and then close it!"')
        self.assertEqual((result["action"], result["target"]), ("type_text", "Open Firefox and then close it!"))

    def test_typing_clarification_reaches_keyboard_approval_and_honors_denial(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = self.context
        app._events = EventBus()
        app._interactions = Mock()
        results = []
        app._events.subscribe("command_result", results.append)
        denial = {"success": False, "status": "denied", "message": "Keyboard input denied."}
        with (
            patch("core.action_policy.check_action", return_value=denial) as permission,
            stable_keyboard_focus(),
            patch("executor.agent_tools.get_desktop_input") as keyboard,
            patch("core.app.execute_action") as execute,
            patch("core.app.save_interaction"),
            patch("core.app.learn_from_interaction"),
        ):
            for command in ("Paste that value here", "Paint", '"Report 7!"'):
                app._process_command_threaded({"text": command})
        self.assertEqual([r["status"] for r in results], ["clarification_required", "clarification_required", "denied"])
        permission.assert_called_once_with("automation:type", fixture_approval("Report 7!"))
        keyboard.assert_not_called()
        execute.assert_not_called()

    def test_provider_question_with_tool_proposal_pauses(self):
        from brain.agent_planner import _parse_plan
        steps, message = _parse_plan(
            '{"steps":[{"tool":"click","input":"unresolved"}],"say":"Which window?"}'
        )
        self.assertEqual(steps, [])
        self.assertEqual(message, "Which window?")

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
