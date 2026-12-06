"""Missing desktop targets must stay unresolved on every planning path."""
import unittest
from unittest.mock import Mock, patch

from automation.planner import build_automation_plan
from brain.agent_planner import plan_steps
from core.app import JarvisApp
from core.command_router import route_command
from core.context_state import ContextState
from core.target_reference import TARGET_QUESTIONS, resolve_target_reference
from utils.events import EventBus


class TargetReferenceTests(unittest.TestCase):
    def test_empty_or_unbound_targets_ask_without_invoking_models(self):
        cases = [
            ("Open the one I meant. Ask me which one if the context is empty.", "open"),
            ("Please launch!", "open"), ("Could you close?", "close"),
            ("Paste", "type"), ("Type that value here. Ask me for it.", "type"),
            ("Terminate the previous process; ask me if unclear.", "close"),
        ]
        with (
            patch("automation.planner._call_provider") as universal,
            patch("brain.agent_planner._call_groq") as groq,
            patch("brain.agent_planner._call_ollama") as local,
        ):
            for command, op in cases:
                with self.subTest(command=command):
                    route = route_command(command)
                    self.assertEqual((route["action"], route["extra"]["operation"]), ("clarify", op))
                    plan = build_automation_plan(command)
                    self.assertEqual((plan.steps, plan.message), ([], TARGET_QUESTIONS[op]))
                    self.assertEqual(plan_steps(command, {}), ([], TARGET_QUESTIONS[op]))
            for provider in (universal, groq, local):
                provider.assert_not_called()

    def test_reference_recognition_preserves_named_or_literal_targets_and_cancel(self):
        for text in ("open Notepad", "open https://example.org/one", 'type "open it"',
                     "close Project One", "find the file I mentioned", "stop"):
            self.assertIsNone(resolve_target_reference(text))
        self.assertEqual(resolve_target_reference("close it", "notepad"), ("close", "notepad"))
        self.assertEqual(resolve_target_reference("close the other one", "notepad"), ("close", ""))

    def test_actual_worker_waits_then_accepts_only_the_supplied_url(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = ContextState()
        app._events = EventBus()
        app._interactions = Mock()
        app._db = Mock()
        results = []
        app._events.subscribe("command_result", results.append)
        target = "https://example.org/Notes?Key=Maple"
        with (
            patch("core.app.execute_automation_plan") as automation,
            patch("core.app.execute_action", return_value={"success": False, "status": "denied",
                                                          "message": "Fixture declined."}) as dispatch,
            patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
        ):
            app._process_command_threaded({"text": "Open the one I meant. Ask me which one if the context is empty."})
            self.assertEqual(results[-1]["status"], "clarification_required")
            dispatch.assert_not_called()
            app._process_command_threaded({"text": target})
            self.assertEqual(results[-1]["status"], "denied")
            dispatch.assert_called_once_with("open_url", target, {})
            automation.assert_not_called()
