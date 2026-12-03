"""Offline evaluation of model-output boundaries and conversation evidence."""
import json
import unittest

from brain.structured_output import parse_ai_response, parse_structured_response
from core.context_state import ContextState


class PlannerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.payload = json.dumps({"steps": [
            {"action": "open_app", "target": "editor", "reason": "first"},
            {"action": "open_app", "target": "editor", "reason": "reworded"},
        ]})

    def test_allowlist_and_budget(self):
        for allowed, budget, count in [
            ([], 3, 0), (set(), 3, 0), (["search"], 3, 0),
            (["open_app"], 0, 0), (None, -1, 0), (["open_app"], 3, 1),
            (None, 3, 1),
        ]:
            with self.subTest(allowed=allowed, budget=budget):
                tools, _ = parse_structured_response(self.payload, allowed, "", budget)
                actions = parse_ai_response(self.payload, allowed, "", budget)["steps"]
                self.assertEqual(len(tools), count)
                self.assertEqual(len(actions), count)

    def test_invalid_extra_does_not_reach_execution(self):
        for extra in [True, [], "arguments", None]:
            payload = json.dumps({"steps": [{"action": "search", "extra": extra}]})
            with self.subTest(extra=extra):
                self.assertEqual(parse_ai_response(payload, ["search"])["steps"], [])


class ContextEvidenceTests(unittest.TestCase):
    def test_unsuccessful_actions_preserve_previous_context(self):
        for outcome in [None, {}, {"success": False}, {"success": "yes"},
                        {"success": True, "status": "denied"}]:
            for action in ["open_app", "open_url", "search", "kill_process"]:
                with self.subTest(action=action, outcome=outcome):
                    context = ContextState()
                    context.update_after_action("open_url", "https://example.org",
                                                {"app": "browser"}, {"success": True})
                    context.set_task(True)
                    target = "browser" if action == "kill_process" else "other"
                    context.update_after_action(action, target, {}, outcome)
                    self.assertEqual(context.current_app, "browser")
                    self.assertEqual(context.current_url, "https://example.org")
                    self.assertEqual(context.last_action, action)
                    self.assertFalse(context.task_in_progress)
