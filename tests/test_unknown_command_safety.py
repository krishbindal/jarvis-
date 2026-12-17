"""A vague command must not silently become executable generated Python."""
import unittest
from unittest.mock import patch

from core import command_router
from core.app import JarvisApp


class RouterSafetyTests(unittest.TestCase):
    def test_unmatched_request_does_not_auto_run_system_agent(self):
        with patch.object(command_router, "match_skill", return_value=None):
            result = command_router.route_step("perform this unfamiliar operation")
        self.assertEqual(result["action"], "unknown")

    def test_generated_code_requires_explicit_wording(self):
        with patch.object(command_router, "match_skill", return_value=None):
            result = command_router.route_step("run generated python to inspect a csv")
        self.assertEqual(result["action"], "skill:system_agent")

    def test_real_skills_leave_workflow_and_file_operations_to_their_handlers(self):
        for command, action in (("run workflow backup", "trigger_n8n"),
                                ("rename file abc to xyz", "rename_file"),
                                ("run generated python to add 2 and 2", "skill:system_agent")):
            self.assertEqual(command_router.route_step(command)["action"], action)

    def test_information_request_is_not_a_desktop_action(self):
        self.assertTrue(JarvisApp._looks_like_information_request("explain neural networks"))
        self.assertFalse(JarvisApp._looks_like_information_request("open notepad"))

    def test_questions_keep_explicit_observation_routes(self):
        for command, action in [
            ("Could you describe my screen?", "describe_screen"),
            ("How are you?", "chat"),
            ("Explain this code", "skill:code_buddy"),
            ("What does this function do?", "skill:code_buddy"),
            ("Summarize this page https://example.org/Case", "skill:browser"),
            ("Explain why people say 'explain this code'", "ai_chat"),
            ("Describe a screenshot and then restart", "ai_chat"),
        ]:
            with self.subTest(command=command):
                self.assertEqual(command_router.route_command(command)["action"], action)

    def test_explicit_source_summary_preserves_address_and_removes_polite_prefix(self):
        from skills import browser_agent
        url = "https://example.org/Case?ID=Jarvis"
        for statement in (f"Summarize {url}", f"Summarize the page {url}"):
            route = command_router.route_command(f"Could you please {statement}")
            self.assertEqual(route["action"], "skill:browser")
            with patch.object(browser_agent, "_run_browser_task") as reader:
                browser_agent.execute(route["target"])
            reader.assert_called_once_with("read", url)

    def test_question_lookup_keeps_the_complete_topic_in_an_active_context(self):
        from core.context_state import ContextState
        app = JarvisApp.__new__(JarvisApp)
        app._context = ContextState()
        app._context.update_after_action("open_app", "firefox", {}, {"success": True})
        lookup = command_router.route_command("What is Rock and Roll?", context=app._context)
        self.assertEqual((lookup["action"], lookup["target"]), ("quick_search", "Rock and Roll"))
        self.assertFalse(app._should_use_agent_loop(lookup))

    def test_direct_planners_cannot_dispatch_explanatory_topics(self):
        from automation.planner import build_automation_plan
        from brain.agent_planner import plan_steps
        with patch("automation.planner._call_provider") as automation, patch("brain.agent_planner.call_provider") as agent:
            question = "Compare sleep and shutdown"
            self.assertEqual(build_automation_plan(question).steps, [])
            self.assertEqual(plan_steps(question, {})[0], [])
            automation.assert_not_called()
            agent.assert_not_called()

    def test_ai_answer_is_not_marked_as_verified_action(self):
        with patch("brain.ai_engine.query_ai", return_value="A possible explanation."):
            result = JarvisApp._answer_conversation("explain caching")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "ai_answer_unverified")
        self.assertIn("not independently verified", result["message"])

    def test_unavailable_ai_is_not_called_a_success(self):
        from brain.ai_engine import QueryStatus
        with patch("brain.ai_engine.query_ai", return_value=QueryStatus.UNAVAILABLE):
            result = JarvisApp._answer_conversation("explain caching")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
