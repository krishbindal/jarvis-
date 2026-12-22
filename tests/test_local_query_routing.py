import unittest
from unittest.mock import Mock, patch

from brain.providers import ollama
from brain.query_routing import score_complexity
from core.app import JarvisApp
from core.direct_requests import direct_request, execute_direct

HARD = "Explain the probability of heads, then compare it to tails for a fair coin."


class LocalQueryRoutingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ollama.config, "LOCAL_MODELS_ONLY", True))
        self.enterContext(patch.object(ollama, "_session_model", "primary:latest"))
        self.enterContext(patch.object(ollama, "_reasoning_model", None))
        self.enterContext(patch.object(ollama, "_available_cache", None))
        self.ask = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))
        self.tag = {"name": "second:latest", "digest": "digest"}
        self.inventory = {"models": [{"name": "primary:latest", "digest": "first"}, self.tag]}
        self.discover = self.enterContext(patch.object(ollama, "_discover", return_value=self.inventory))
        result = Mock(status_code=200)
        result.json.return_value = {"done": True, "message": {"content": "example"}}
        self.post = self.enterContext(patch.object(ollama.requests, "post", return_value=result))

    def choose(self):
        return execute_direct(direct_request("Use reasoning model second"), "text", None)

    def test_primary_and_secondary_routes_do_not_change_planner_model(self):
        self.assertTrue(self.choose()["success"])
        for prompt, tag, budget in (("Hi", "primary:latest", 512), (HARD, "second:latest", 1024)):
            answer = JarvisApp._answer_conversation(prompt)
            self.assertEqual(answer["local_route"]["model"], tag)
            self.assertEqual(self.post.call_args.kwargs["json"]["model"], tag)
            self.assertEqual(self.post.call_args.kwargs["json"]["options"]["num_predict"], budget)
            self.assertFalse(answer["local_route"]["fallback"])
        self.assertEqual(ollama.active_model(), "primary:latest")
        ollama.OllamaProvider().query_json("rules", HARD, {})
        self.assertEqual(self.post.call_args.kwargs["json"]["model"], "primary:latest")
        self.assertIn("second:latest", ollama.model_status()["message"])
        self.assertTrue(execute_direct(direct_request("Clear reasoning model"), "text", None)["success"])
        self.assertFalse(ollama.routing_enabled())

    def test_unavailable_changed_and_remote_tags_fall_back_before_prompt(self):
        for change in ({"digest": "replaced"}, {"remote_host": "remote"}, {"name": "gone"}):
            self.assertTrue(self.choose()["success"])
            with patch.dict(self.tag, change):
                out = JarvisApp._answer_conversation(HARD)
                self.assertTrue(out["local_route"]["fallback"])
                self.assertEqual(self.post.call_args.kwargs["json"]["model"], "primary:latest")

    def test_no_unapproved_route_or_silent_cloud_switch(self):
        self.ask.return_value = False
        self.assertFalse(self.choose()["success"])
        self.ask.return_value = True
        with patch.dict(self.tag, {"digest": None}):
            self.assertFalse(self.choose()["success"])
        with patch.object(ollama.config, "LOCAL_MODELS_ONLY", False):
            self.assertFalse(self.choose()["success"])
        self.assertFalse(ollama.routing_enabled())
        self.post.assert_not_called()

    def test_growth_in_budget_is_bounded(self):
        query = "Explain this equation step 1 then generate code `f(x)`?\n" * 24
        self.assertEqual(score_complexity(query).budget, 2048)
        self.assertLess(score_complexity("hello").score, score_complexity(HARD).score)
