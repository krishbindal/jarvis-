"""Only the previous attributable AI exchange can ground an explanation follow-up."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from core.app import JarvisApp
from core.command_router import target_reply
from core.context_state import ContextState
from core.conversation import is_explanation_followup
from memory import memory_store as store
from memory.database import MemoryDB
from utils.events import EventBus


class ExplanationFollowupTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = str(Path(folder) / "history.sqlite")
        self.enterContext(patch.object(store, "_DB", MemoryDB(self.path)))
        slots = self.enterContext(patch.object(store, "_EMBEDDING_SLOTS"))
        slots.acquire.return_value = False
        self.enterContext(patch("core.app.learn_from_interaction"))
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._context = ContextState()
        self.app._events = EventBus()
        self.app._interactions = Mock()
        self.results = []
        self.app._events.subscribe("command_result", self.results.append)
        self.model = self.enterContext(patch("brain.ai_engine.query_ai", return_value="Example reply."))
        for name in ("_run_automation_flow", "_run_agent_loop"):
            mock = self.enterContext(patch.object(self.app, name))
            self.addCleanup(mock.assert_not_called)
        tool = self.enterContext(patch("core.app.execute_action"))
        self.addCleanup(tool.assert_not_called)

    def ask(self, text, source="text", **extra):
        self.app._process_command_threaded({"text": text, "source": source, **extra})
        return self.results[-1]

    def test_explanation_and_example_across_reopened_database(self):
        store.save_interaction("sensitive earlier command", [], {"message": "private tool output"}, source="text")
        first = self.ask("Could you explain recursion?")
        self.assertEqual(first["status"], "ai_answer_unverified")
        self.assertEqual(self.model.call_args.args, ("Could you explain recursion?",))
        with patch.object(store, "_DB", MemoryDB(self.path)):
            second = self.ask("Give me an example.")
        self.assertEqual(second["status"], "ai_answer_unverified")
        prompt = json.loads(self.model.call_args.args[0])
        self.assertEqual(prompt, {"previous_question": "Could you explain recursion?",
                                  "previous_unverified_answer": first["message"],
                                  "current_question": "Give me an example."})
        self.assertFalse(second["success"])

    def test_missing_history_binds_next_short_voice_topic_without_tools(self):
        result = self.ask("What did you mean by that?", source="voice")
        self.assertEqual(result["status"], "clarification_required")
        self.model.assert_not_called()
        token = self.app._context.voice_question_number()
        self.assertIsNotNone(token)
        result = self.ask("Calculator", source="voice", voice_reply_only=True, voice_reply_to=token)
        self.assertEqual(result["status"], "ai_answer_unverified")
        self.assertIn("Calculator", self.model.call_args.args[0])

    def test_legacy_other_channel_and_tool_results_stay_private(self):
        for source, action in [(None, None), ("voice", "ai_chat"), ("text", "open_app")]:
            with self.subTest(source=source, action=action):
                self.app._context.clear()
                store.save_interaction("private request", [], {
                    "action": action, "status": "ai_answer_unverified", "message": "private result"
                }, source=source)
                result = self.ask("Tell me more.")
                self.assertEqual(result["status"], "clarification_required")
                self.model.assert_not_called()

    def test_autonomy_or_unreadable_history_never_sends_an_exchange(self):
        with patch("core.app.latest_conversation_turn", side_effect=sqlite3.OperationalError) as read:
            self.assertEqual(self.ask("Why?", source="autonomy")["status"], "clarification_required")
            read.assert_not_called()
            self.assertEqual(self.ask("Why?")["status"], "memory_unavailable")
        self.model.assert_not_called()

    def test_topic_can_be_cancelled_or_replaced_by_a_full_command(self):
        self.assertIsNone(target_reply("explain", "Cancel"))
        self.assertIsNone(target_reply("explain", "Open Notepad"))
        self.assertEqual(target_reply("explain", "open source software")["action"], "explain_topic")
        self.assertEqual(target_reply("explain", "Open", answer_only=True)["action"], "explain_topic")

    def test_followups_only_match_complete_questions(self):
        for question in ("Why?", "Is that always true?", "Could you explain it in simpler terms?",
                         "Please show me another example.", "What did you mean?"):
            self.assertTrue(is_explanation_followup(question), question)
        for command in ("do it again", "give me an example and then close the app",
                        "give me an example of a regular expression", "type 'why?'"):
            self.assertFalse(is_explanation_followup(command), command)

    def test_hypothetical_and_advice_questions_never_dispatch_mentioned_actions(self):
        for question in (
            "What happens if I restart?", "When should I mute the speakers?",
            "Is it safe to lock the screen?", "Where can I learn how to shut down my PC?",
            "Do you know how to set a reminder?", "Should I stop the process?",
            "Which apps can open and edit PDFs?", "Could you tell me whether I should restart?",
        ):
            with self.subTest(question=question):
                self.assertEqual(self.ask(question)["status"], "ai_answer_unverified")
                self.assertEqual(self.model.call_args.args, (question,))

    def test_explicit_foreground_question_uses_observed_status(self):
        with patch("core.app.agent_tools.get_active_app", return_value={
            "success": False, "status": "unavailable", "message": "No foreground window."
        }) as observe:
            answer = self.ask("Which application is currently active?")
        observe.assert_called_once_with()
        self.model.assert_not_called()
        self.assertEqual(answer["status"], "unavailable")

    def test_direct_foreground_planner_observes_once(self):
        from brain.agent_planner import plan_steps
        with patch("brain.agent_planner.call_provider") as provider:
            command = "Tell me which application is currently active."
            steps, _ = plan_steps(command, {})
            self.assertEqual([step["tool"] for step in steps], ["get_active_app"])
            self.assertEqual(plan_steps(command, {}, feedback="observation received")[0], [])
            provider.assert_not_called()

    def test_question_topics_reach_chat_whole_without_executing_mentioned_actions(self):
        for question in (
            "Compare HTTP and HTTPS",
            "Hey Jarvis, please compare pause and stop",
            "Explain how to type and open Notepad",
            "Why do people say 'stop and open Notepad'?",
            "How do I restart my computer?",
            "Please explain why people say 'take a screenshot'",
        ):
            with self.subTest(question=question):
                self.assertEqual(self.ask(question)["status"], "ai_answer_unverified")
                self.assertEqual(self.model.call_args.args, (question,))
