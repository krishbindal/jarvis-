"""Literal text and web addresses must survive splitting, routing and approval."""
import unittest
from tests.keyboard_fixture import stable_keyboard_focus, fixture_approval
from unittest.mock import Mock, call, patch

from automation.planner import build_automation_plan
from core.app import JarvisApp
from core.command_parser import split_multi_step
from core.command_router import route_command
from core.context_state import ContextState
from utils.events import EventBus


class LiteralOperandsTests(unittest.TestCase):
    def setUp(self):
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._context = ContextState()
        self.app._interactions = Mock()
        self.app._events = EventBus()
        self.app._db = Mock()
        self.results = []
        self.app._events.subscribe("command_result", self.results.append)
        self.enterContext(patch("core.app.save_interaction"))
        self.enterContext(patch("core.app.learn_from_interaction"))

    def test_quoted_instruction_is_one_approved_keyboard_action(self):
        value = "Maple  17 and then open Notepad; Please keep Jarvis!"
        command = f'Please type "{value}"'
        with (
            patch("core.action_policy.check_action", return_value=None) as approval,
            stable_keyboard_focus(),
            patch("executor.agent_tools.get_desktop_input") as keyboard,
            patch("core.app.execute_action") as other,
            patch.object(self.app, "_run_automation_flow") as automation,
        ):
            self.app._process_command_threaded({"text": command})
            approval.assert_called_once_with("automation:type", fixture_approval(value))
            self.assertEqual(keyboard.return_value.press.call_args_list, [call(c, _pause=False) for c in value])
            other.assert_not_called()
            automation.assert_not_called()
        self.assertEqual(self.results[-1]["status"], "success")

    def test_denied_literal_in_compound_stops_before_the_following_action(self):
        command = "type 'Please wait and then close Chrome' and then open Notepad"
        denial = {"status": "denied", "success": False, "message": "Denied in test."}
        with (
            patch("core.action_policy.check_action", return_value=denial) as approval,
            stable_keyboard_focus(),
            patch("executor.agent_tools.get_desktop_input") as keyboard,
            patch("core.app.execute_action") as other,
        ):
            self.app._process_command_threaded({"text": command})
        approval.assert_called_once_with("automation:type", fixture_approval("Please wait and then close Chrome"))
        keyboard.assert_not_called()
        other.assert_not_called()
        self.assertFalse(self.results[-1]["success"])

    def test_stop_during_approved_typing_prevents_remaining_keys_and_next_action(self):
        from core.command_control import CommandGate, command_scope
        gate = CommandGate()
        with (
            command_scope(gate.begin()),
            stable_keyboard_focus(),
            patch("core.action_policy.check_action", return_value=None) as approval,
            patch("executor.agent_tools.get_desktop_input") as keyboard,
            patch("core.app.execute_action") as other,
        ):
            keyboard.return_value.press.side_effect = lambda *args, **kwargs: gate.interrupt()
            self.app._process_command_threaded({"text": 'Type "ABC" and then open Notepad'})
        approval.assert_called_once_with("automation:type", fixture_approval("ABC"))
        keyboard.return_value.press.assert_called_once_with("A", _pause=False)
        other.assert_not_called()
        result = self.results[-1]
        self.assertEqual(result["status"], "cancelled")
        self.assertIn("1 of 3", result["steps"][0]["message"])

    def test_closed_gate_prevents_keyboard_backend_initialization(self):
        from core.command_control import CommandGate, command_scope
        from executor.agent_tools import type_text
        gate = CommandGate()
        with command_scope(gate.begin()), patch("executor.agent_tools.get_desktop_input") as keyboard:
            gate.close()
            result = type_text("ABC")
        keyboard.assert_not_called()
        self.assertEqual((result["status"], result["characters_sent"]), ("cancelled", 0))

    def test_shortcut_worker_preserves_operand_and_asks_once_without_a_provider(self):
        keyboard_path = "executor.agent_tools.get_desktop_input"
        with (
            stable_keyboard_focus(), patch(keyboard_path) as backend,
            patch("core.action_policy.check_action", return_value=None) as approval,
            patch.object(self.app, "_run_agent_loop") as agent,
            patch.object(self.app, "_run_automation_flow") as automation,
            patch("core.app.execute_action") as other,
        ):
            backend.return_value.platformModule.keyboardMapping = {"ctrl": 37, "a": 38}
            self.app._process_command_threaded({"text": "Please press Ctrl + A in the active window."})
        self.assertTrue(self.results[-1]["success"])
        self.assertEqual(self.results[-1]["action"], "press_key")
        approval.assert_called_once_with("automation:press_key", {"Window": "Fixture (0x17)", "Shortcut": "ctrl+a"})
        self.assertEqual([c.args for c in backend.return_value.keyDown.call_args_list], [("ctrl",), ("a",)])
        agent.assert_not_called()
        automation.assert_not_called()
        other.assert_not_called()

    def test_shortcut_denial_stops_a_compound_keyboard_request(self):
        denial = {"success": False, "status": "approval_required", "message": "Denied by fixture"}
        with (
            stable_keyboard_focus(), patch("core.action_policy.check_action", return_value=denial) as approval,
            patch("executor.agent_tools.get_desktop_input") as keyboard,
            patch.object(self.app, "_run_agent_loop") as agent,
        ):
            self.app._process_command_threaded({"text": "Press Ctrl+S and then press Escape"})
        self.assertFalse(self.results[-1]["success"])
        self.assertEqual(len(self.results[-1]["steps"]), 1)
        approval.assert_called_once()
        keyboard.assert_not_called()
        agent.assert_not_called()

    def test_shortcut_planning_preserves_case_and_does_not_repeat_with_feedback(self):
        from brain.agent_planner import plan_steps
        with patch("brain.agent_planner.call_provider") as model, patch("automation.planner._call_provider") as automation:
            for cmd, value in (("Press A", "A"), ("Press the End key.", "End"),
                               ("Press Ctrl++", "Ctrl++"), ("Press Ctrl+,", "Ctrl+,")):
                with self.subTest(command=cmd):
                    step, = build_automation_plan(cmd).steps
                    self.assertEqual((step.action, step.target), ("press_key", value))
                    planned, _ = plan_steps(cmd, {})
                    self.assertEqual((planned[0]["tool"], planned[0]["input"]), ("press_key", value))
                    self.assertEqual(plan_steps(cmd, {}, feedback="prior result")[0], [])
            automation.assert_not_called()
            model.assert_not_called()
        self.assertEqual(route_command("How do I press Ctrl+S?")["action"], "ai_chat")
        self.assertNotEqual(route_command("press the blue button")["action"], "press_key")
        self.assertNotEqual(route_command("press Ctrl+S in another application")["action"], "press_key")

    def test_explicit_urls_keep_case_parameters_and_browser(self):
        url = "https://example.org/Case/Please?Key=Jarvis%2FA#Top"
        for prefix in ("open", "navigate to", "visit"):
            cmd = f"{prefix} {url} in Firefox"
            with self.subTest(command=cmd):
                route = route_command(cmd)
                self.assertEqual((route["target"], route["extra"]["app"]), (url, "firefox"))
                step, = build_automation_plan(cmd).steps
                self.assertEqual((step.action, step.target, step.app), ("open_url", url, "firefox"))

    def test_mixed_connectors_and_apostrophes_preserve_outer_steps(self):
        cmd = 'open Chrome then type "Don\'t change  A and B" and also open Notepad'
        actions = route_command(cmd)
        self.assertEqual([step["action"] for step in actions], ["open_app", "type_text", "open_app"])
        self.assertEqual(actions[1]["target"], "Don't change  A and B")
        self.assertEqual(split_multi_step("open Chris' notes and then close it"), ["open chris' notes", "close it"])

    def test_unclosed_quote_cannot_emit_an_embedded_command(self):
        cmd = 'paste "abc and then open Notepad'
        self.assertEqual(route_command(cmd)["action"], "clarify")
        with patch("automation.planner._call_provider") as provider:
            self.assertFalse(build_automation_plan(cmd).steps)
            provider.assert_not_called()

    def test_partial_automation_match_hands_the_whole_request_back_to_router(self):
        with patch("automation.planner._call_provider") as provider:
            plan = build_automation_plan("open Notepad and then explain recursion")
        self.assertEqual(plan.steps, [])
        self.assertEqual(plan.source, "partial_match")
        provider.assert_not_called()

    def test_literal_url_reaches_requested_browser_intact(self):
        url = "https://example.org/Please/MapLe?Key=Jarvis%2FA#Top"
        with patch("core.action_registry.IS_WINDOWS", False), patch("core.action_registry.webbrowser.get") as browser:
            browser.return_value.open.return_value = True
            self.app._process_command_threaded({"text": f"Open {url} in Edge"})
        browser.assert_called_once_with("msedge")
        browser.return_value.open.assert_called_once_with(url)
        self.assertTrue(self.results[-1]["success"])

    def test_mixed_request_reports_both_clauses_and_limits_explanation_to_chat(self):
        with (
            patch("core.app.execute_action", return_value={"success": True, "status": "success"}) as launch,
            patch.object(self.app, "_answer_conversation", return_value={
                "success": False, "status": "ai_answer_unverified", "message": "Recursion fixture."
            }) as chat,
            patch.object(self.app, "_handle_unknown") as unknown,
        ):
            self.app._process_command_threaded({"text": "open Notepad and then explain recursion"})
        launch.assert_called_once()
        chat.assert_called_once_with("explain recursion")
        unknown.assert_not_called()
        result = self.results[-1]
        self.assertEqual(result["status"], "partial")
        self.assertEqual([s["action"] for s in result["steps"]], ["open_app", "ai_chat"])

    def test_polite_quoted_operands_preserve_spaces_and_case(self):
        for prefix in ("Can you please", "I want you to", "Go ahead and"):
            with self.subTest(prefix=prefix):
                command = f'{prefix} type the exact text "  Jarvis and Please  "'
                step, = build_automation_plan(command).steps
                self.assertEqual(step.target, "  Jarvis and Please  ")
                self.assertEqual(route_command(command)["target"], step.target)

    def test_keyboard_feedback_omits_text_and_rejects_unsupported_characters_up_front(self):
        from core.interaction_loop import InteractionLoop
        from executor.agent_tools import type_text

        value = "Private SAMPLE"
        with stable_keyboard_focus(), patch("core.action_policy.check_action", return_value=None), patch("executor.agent_tools.get_desktop_input") as keyboard:
            self.assertEqual(type_text(value + "é")["status"], "unsupported_text")
            keyboard.assert_not_called()
            sent = type_text(value)
            self.assertTrue(sent["success"])
            self.assertEqual(keyboard.return_value.press.call_args_list, [call(c, _pause=False) for c in value])
            self.assertNotIn(value, sent["message"])
        with patch("core.interaction_loop.speak") as speak:
            for action in ("type", "type_text"):
                InteractionLoop(self.app._events).narrate_action(action, value)
                speak.assert_called_with("Typing")
