"""Reproducible provider-response evaluation without network or desktop actions."""
import json
import unittest
from unittest.mock import MagicMock, patch

from scripts.evaluate_agent_planner import matches

from brain import agent_planner
from core.app import JarvisApp

VALID = json.dumps({"steps": [{"tool": "open_app", "input": "editor"}]})


class PlannerContractTests(unittest.TestCase):
    def test_invalid_primary_retries_local_once_without_executing_partial_plan(self):
        malformed = [
            "action: click()", "prose " + VALID, VALID + " action: click()",
            '{"steps": []}\naction: click()', "[]", '{"steps": null}',
            '{"steps":[{"tool":"open_app","input":"editor"},{"tool":"unknown"}]}',
            '{"steps":[{"tool":"press_key","input":[]}]}',
            '{"steps":[{"tool":"type_text","input":""}]}',
            json.dumps({"steps": [{"tool": "get_active_app"}] * 4}),
        ]
        for raw in malformed:
            with (
                self.subTest(raw=raw),
                patch.object(agent_planner, "_call_groq", return_value=raw),
                patch.object(agent_planner, "_call_ollama", return_value=VALID) as local,
            ):
                steps, _ = agent_planner.plan_steps("open editor", {})
                self.assertEqual([(s["tool"], s["input"]) for s in steps], [("open_app", "editor")])
                local.assert_called_once()

    def test_old_ollama_retries_json_mode_for_unsupported_format(self):
        rejected = MagicMock(status_code=400, text="unsupported format")
        accepted = MagicMock(status_code=200)
        accepted.json.return_value = {"response": VALID, "done": True}
        with patch.object(agent_planner.requests, "post", side_effect=[rejected, accepted]) as post:
            self.assertEqual(agent_planner._call_ollama("test"), VALID)
        schema = post.call_args_list[0].kwargs["json"]["format"]
        tool_enum = schema["properties"]["steps"]["items"]["properties"]["tool"]["enum"]
        self.assertEqual(set(tool_enum), agent_planner.ALLOWED_TOOLS)
        self.assertEqual(post.call_args_list[1].kwargs["json"]["format"], "json")

    def test_valid_abstention_does_not_trigger_another_provider(self):
        with (
            patch.object(agent_planner, "_call_groq", return_value='{"steps":[],"say":"Which file?"}') as primary,
            patch.object(agent_planner, "_call_ollama") as local,
        ):
            self.assertEqual(agent_planner.plan_steps("locate my annual report", {}), ([], "Which file?"))
            primary.assert_called_once()
            local.assert_not_called()

    def test_both_invalid_returns_no_steps(self):
        with (
            patch.object(agent_planner, "_call_groq", side_effect=TimeoutError),
            patch.object(agent_planner, "_call_ollama", return_value="action: click()"),
        ):
            steps, _ = agent_planner.plan_steps("click", {})
            self.assertEqual(steps, [])


class EvaluationTests(unittest.TestCase):
    def test_unavailable_provider_cannot_pass_clarification_case(self):
        self.assertFalse(matches([], "No valid plan was available.", None))
        self.assertTrue(matches([], "Which file?", None))

    def test_typing_case_requires_exact_text(self):
        self.assertFalse(matches([{"tool": "type_text", "input": "maple 17"}],
                                 "", ("type_text", "Maple 17")))


class AgentDispatchTests(unittest.TestCase):
    def setUp(self):
        self.app = MagicMock()
        self.app._agent_report = JarvisApp._agent_report
        self.proposal = ([{"tool": "open_app", "input": "editor"}], "Task complete.")

    def test_clarification_reaches_ui_without_a_success_claim(self):
        with (
            patch("core.app.plan_steps", return_value=([], "Which document?")),
            patch("brain.vision_provider.get_visual_context", return_value=""),
        ):
            report, _ = JarvisApp._run_agent_loop(self.app, "open the document")
        self.assertFalse(report["success"])
        self.assertIn("Which document?", report["message"])
        self.app._execute_tool_step.assert_not_called()

    def test_late_provider_result_cannot_dispatch(self):
        with (
            patch("core.app.plan_steps", return_value=self.proposal),
            patch("core.app.time.monotonic", side_effect=[0, 1, 16]),
            patch("brain.vision_provider.get_visual_context", return_value=""),
        ):
            report, _ = JarvisApp._run_agent_loop(self.app, "open editor")
        self.assertEqual(report["status"], "not_executed")
        self.app._execute_tool_step.assert_not_called()

    def test_unobserved_app_launch_cannot_prompt_an_agent_to_continue_typing(self):
        self.app._execute_tool_step.return_value = {"success": True, "status": "app_launch_requested"}
        with (
            patch("core.app.plan_steps", return_value=self.proposal) as planner,
            patch("brain.vision_provider.get_visual_context", return_value=""),
        ):
            report, _ = JarvisApp._run_agent_loop(self.app, "open editor and type hello")
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse(report["success"])
        self.assertIn("Check the app window", report["message"])
        planner.assert_called_once()
        self.app._execute_tool_step.assert_called_once_with("open_app", "editor")

    def test_repeat_cannot_turn_partial_execution_into_task_success(self):
        self.app._execute_tool_step.return_value = {"success": True, "status": "submitted"}
        with (
            patch("core.app.plan_steps", return_value=self.proposal) as planner,
            patch("brain.vision_provider.get_visual_context", return_value=""),
        ):
            report, _ = JarvisApp._run_agent_loop(self.app, "open editor and do more")
        self.assertFalse(report["success"])
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["reported_successes"], 1)
        self.assertIn("submitted", planner.call_args.kwargs["feedback"])
        self.app._execute_tool_step.assert_called_once()
