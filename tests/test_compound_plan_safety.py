"""Check the command interpreter reached by unknown clauses in compound requests."""
from contextlib import nullcontext
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from brain.ai_engine import interpret_command
from brain.agent_planner import _parse_plan
from brain.providers.base import ProviderWithheldAnswer, _safe_json_extract, _validate_steps
from brain.providers.gemini import GeminiProvider
from brain.providers.groq import GroqProvider
from brain.providers.ollama import OllamaProvider
from core.app import JarvisApp
from core.context_state import ContextState
from utils.events import EventBus


class CompoundPlanTests(unittest.TestCase):
    def setUp(self):
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._context = ContextState()
        self.app._events = EventBus()
        self.app._interactions = Mock()
        self.results = []
        self.app._events.subscribe("command_result", self.results.append)
        for name in ("save_interaction", "learn_from_interaction", "get_recent_history", "get_relevant_context"):
            self.enterContext(patch("core.app." + name, return_value=[]))
        self.planner = self.enterContext(patch("core.app.interpret_command"))
        self.action = self.enterContext(patch("core.app.execute_action", return_value={"success": True}))
        self.following = self.enterContext(patch.object(self.app, "_execute_tool_step", return_value={"success": True}))
        self.address = "https://example.org/Guide?q=AbC"

    def test_unknown_clause_cannot_guess_destinations_or_run_a_prefix(self):
        for action, target in (
            ("open_url", self.address), ("open_dynamic", self.address), ("open_app", self.address),
            ("open_app", 'name="' + self.address + '"'), ("download_file", self.address),
            ("download_video", self.address), ("skill:browser", "go to " + self.address),
            ("skill:browser", "read this page " + self.address), ("skill:browser", "browse example.org"),
        ):
            with self.subTest(action=action, target=target):
                self.planner.return_value = {"steps": [
                    {"action": "open_app", "target": "notepad"}, {"action": action, "target": target},
                ]}
                self.app._process_command_threaded({"text": "Find my missing page and then press End"})
                self.assertEqual(self.results[-1]["steps"][0]["status"], "clarification_required")
                self.assertFalse(self.results[-1]["success"])
        self.action.assert_not_called()
        self.following.assert_not_called()

    def test_question_with_proposed_tools_stops_the_rest_of_the_command(self):
        self.planner.return_value = {"steps": [{"action": "open_app", "target": "chrome"}],
                                     "message": "Which site?"}
        self.app._process_command_threaded({"text": "Find my missing page and then press End"})
        self.assertIn("Which site?", self.results[-1]["message"])
        self.action.assert_not_called()
        self.following.assert_not_called()

    def test_grounded_original_case_reaches_execution(self):
        self.planner.return_value = {"steps": [{"action": "open_url", "target": self.address}]}
        clause = "Direct my session to " + self.address
        self.app._process_command_threaded({"text": clause + " and then press End"})
        self.assertEqual(self.planner.call_args.args[0], clause)
        self.action.assert_called_once_with("open_url", self.address, {}, previous_result=None)
        self.following.assert_called_once_with("press_key", "End")

    def test_changed_path_case_and_unrelated_history_fail_grounding(self):
        self.app._context.update_after_action("open_url", self.address, {}, {"success": True})
        self.planner.return_value = {"steps": [{"action": "open_url", "target": self.address}]}
        result, _ = self.app._handle_unknown("Direct my session to " + self.address.lower(), {})
        self.assertEqual(result["status"], "clarification_required")
        self.action.assert_not_called()
        result, _ = self.app._handle_unknown("Reopen this page", {})
        self.assertTrue(result["success"])
        self.action.assert_called_once()

    def test_repeated_actions_and_forged_context_rejected_as_a_whole(self):
        step = {"action": "open_url", "target": self.address}
        for steps in ([step, step], [{**step, "extra": {"resolved_url": "https://example.net"}}]):
            self.planner.return_value = _validate_steps({"steps": steps})
            result, _ = self.app._handle_unknown("Go to " + self.address, {})
            self.assertEqual(result["status"], "invalid_plan")
        self.action.assert_not_called()
        self.assertIsNone(self.app._context.current_url)


class CommandCompletionTests(unittest.TestCase):
    proposal = json.dumps({"steps": [{"action": "open_app", "target": "notepad"}]})

    def test_surrounding_prose_and_duplicate_fields_rejected(self):
        for proposal in ('{"steps":[],"message":"empty","emotion":NaN}', "Use " + self.proposal, self.proposal + " now", "[" + self.proposal + "]",
                         '{"steps":[],"steps":[{"action":"open_app"}]}',
                         '{"steps":[{"action":"open_app","target":"one","target":"two"}]}'):
            self.assertEqual(_safe_json_extract(proposal), {})
        with self.assertRaises(ValueError):
            _parse_plan('{"steps":[],"steps":[{"tool":"click","input":"submit"}]}')

    def test_long_question_removes_steps_before_message_truncation(self):
        result = _validate_steps({"steps": [{"action": "open_app", "target": "chrome"}],
                                  "message": "Please clarify " + "which one " * 40 + "?"})
        self.assertEqual(result["steps"], [])
        self.assertEqual(result["status"], "clarification_required")
        self.assertTrue(result["message"].endswith("?"))
        steps, question = _parse_plan(json.dumps({"steps": [], "say": "Which " + "label " * 40 + "?"}))
        self.assertEqual(steps, [])
        self.assertTrue(question.endswith("?"))

    def test_groq_filter_prevents_retry_and_provider_fallback(self):
        client = Mock()
        client.chat.completions.create.return_value.choices = [
            SimpleNamespace(finish_reason="content_filter", message=SimpleNamespace(content=self.proposal))]
        fallback = Mock()
        with (
            patch("brain.providers.groq.GROQ_API_KEY", "fixture"),
            patch("brain.providers.groq.Groq", return_value=client),
            patch("brain.ai_engine.registry.get_providers", return_value=[GroqProvider(), fallback]),
            patch("brain.vision_provider.get_visual_context", return_value=""),
            patch("memory.personality.get_personality_context", return_value=""),
            patch("memory.personality.get_user_name", return_value=""),
        ):
            result = interpret_command("synthetic command")
        self.assertEqual(result["status"], "withheld")
        self.assertFalse(result["steps"])
        client.chat.completions.create.assert_called_once()
        fallback.generate_command.assert_not_called()

    def test_gemini_blocked_and_ollama_incomplete_json_cannot_become_commands(self):
        reply = SimpleNamespace(prompt_feedback=None, candidates=[SimpleNamespace(finish_reason="SAFETY")],
                                text=self.proposal)
        with patch.object(GeminiProvider, "is_available", return_value=True), patch(
            "brain.providers.gemini.generate_content", return_value=reply
        ), self.assertRaises(ProviderWithheldAnswer):
            GeminiProvider().generate_command("rules", "", "command")
        response = Mock(status_code=200)
        with patch.object(OllamaProvider, "is_available", return_value=True), patch(
            "brain.providers.ollama.requests.post", return_value=response
        ):
            for meta in ({"done": False}, {"done_reason": "length"}):
                response.json.return_value = {"message": {"content": self.proposal}, **meta}
                with self.assertRaises(ValueError):
                    OllamaProvider().generate_command("rules", "", "command")

    def test_agent_rejects_duplicate_tools_and_preserves_literal_whitespace(self):
        step = {"tool": "type_text", "input": "  Maple\n17 "}
        steps, _ = _parse_plan(json.dumps({"steps": [step]}))
        self.assertEqual(steps[0]["input"], step["input"])
        with self.assertRaises(ValueError):
            _parse_plan(json.dumps({"steps": [step, step]}))

    def test_agent_stops_on_groq_refusal_and_rejects_truncated_local_proposal(self):
        from brain.agent_planner import plan_steps

        valid = '{"steps":[{"tool":"open_app","input":"notepad"}]}'
        client = Mock()
        client.chat.completions.create.return_value.choices = [
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=valid, refusal="withheld"))]
        with (
            patch("brain.agent_planner.GROQ_API_KEY", "fixture"),
            patch("brain.agent_planner.Groq", return_value=nullcontext(client)),
            patch("brain.agent_planner.requests.post") as local,
        ):
            steps, message = plan_steps("Bring my editor forward", {})
            self.assertEqual(steps, [])
            self.assertIn("withheld", message)
            local.assert_not_called()
        with patch("brain.agent_planner.GROQ_API_KEY", ""), patch("brain.agent_planner.requests.post") as local:
            local.return_value.status_code = 200
            local.return_value.json.return_value = {"response": valid, "done": False}
            self.assertEqual(plan_steps("Bring my editor forward", {})[0], [])
