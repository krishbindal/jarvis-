"""Local recall must report stored evidence without planning or replaying commands."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from core.app import JarvisApp
from core.context_state import ContextState
from core.interaction_loop import InteractionLoop
from memory import memory_store as store
from memory.database import MemoryDB
from memory.recall import recall_subject
from utils.events import EventBus


class ConversationRecallTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = str(Path(folder) / "history.sqlite")
        self.db = MemoryDB(self.path)
        self.enterContext(patch.object(store, "_DB", self.db))
        self.slots = self.enterContext(patch.object(store, "_EMBEDDING_SLOTS"))
        self.slots.acquire.return_value = False
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._context = ContextState()
        self.app._events = EventBus()
        self.app._interactions = InteractionLoop(self.app._events)
        self.speech = self.enterContext(patch("core.interaction_loop.speak"))
        self.results = []
        self.app._events.subscribe("command_result", self.results.append)

    def ask(self, text, **metadata):
        self.app._process_command_threaded({"text": text, **metadata})
        return self.results[-1]

    def test_normal_command_and_recall_after_reopening_database(self):
        denied = {"status": "denied", "success": False, "message": "Approval declined."}
        with (
            patch("core.app.learn_from_interaction"),
            patch("core.app.execute_action", return_value=denied) as execute,
        ):
            self.assertEqual(self.ask("Close Notepad!")["status"], "denied")
            execute.assert_called_once()
        self.speech.reset_mock()
        store.save_interaction("background job", [], {"message": "background output"}, source="autonomy")
        self.db.add_interaction("knowledge_source", "document text")
        with (
            patch.object(store, "_DB", MemoryDB(self.path)),
            patch("core.app.route_command") as router,
            patch.object(self.app, "_run_automation_flow") as planner,
            patch("core.app.execute_action") as replay,
            patch("core.app.learn_from_interaction") as learn,
            patch("core.app.save_interaction") as save,
        ):
            self.assertIn("Close Notepad!", self.ask("What did I just ask?")["message"])
            reply = self.ask("What was your last reply?", source="voice")
            self.assertEqual(reply["status"], "memory_recalled")
            self.assertIn("Approval declined.", reply["message"])
            outcome = self.ask("What happened to my last command?")
            self.assertIn("denied", outcome["message"])
            self.assertIn("Approval declined.", outcome["message"])
            self.assertIn("Close Notepad!", self.ask("Show me my last message.")["message"])
            for unused in (router, planner, replay, learn, save):
                unused.assert_not_called()
        self.assertEqual(self.speech.call_count, 4)
        for call in self.speech.call_args_list:
            self.assertEqual(call.args, ("See the conversation history result on screen.",))

    def test_displayed_reply_precedes_raw_output_and_markup_stays_literal(self):
        message = '<b>Visible result</b>' + 'a' * 550 + ' visible tail'
        store.save_interaction("test", [], {"output": "raw value", "message": message}, source="text")
        result = self.ask("What did you just tell me?")
        self.assertIn(message, result["message"])
        self.assertNotIn("raw value", result["message"])
        try:
            from PySide6.QtCore import QCoreApplication, QEvent, Qt
            from PySide6.QtWidgets import QApplication
            from ui.main_window import JarvisWindow
        except ImportError:
            self.skipTest("Qt not installed")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        window = JarvisWindow(self.app._events)
        try:
            self.ask("What was your last reply?")
            app.processEvents()
            self.assertEqual(window.status_label.text(), "LOCAL CONVERSATION HISTORY")
            self.assertEqual(window.execution_label.textFormat(), Qt.TextFormat.PlainText)
            self.assertIn(message, window.console.toPlainText())
        finally:
            window.close()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.quit()

    def test_pending_question_survives_valid_and_stale_voice_recall(self):
        self.db.add_interaction("user", "Pending text")
        self.app._context.ask_for_target("open", "voice")
        number = self.app._context.voice_question_number()
        for token, expected in [(number + 1, "stale_reply"), (number, "memory_recalled")]:
            result = self.ask("What did I just ask?", source="voice", voice_reply_to=token)
            self.assertEqual(result["status"], expected)
        self.assertEqual(self.app._context.take_target_question("voice", number=number), "open")

    def test_empty_unavailable_and_nonhuman_requests(self):
        self.assertEqual(self.ask("What was my last command?")["status"], "memory_empty")
        with patch.object(self.db, "latest_conversation_turn", side_effect=sqlite3.OperationalError) as read:
            self.assertEqual(self.ask("What was my last command?", source="autonomy")["status"], "unavailable")
            read.assert_not_called()
            self.assertEqual(self.ask("What was my last command?")["status"], "memory_unavailable")

    def test_legacy_transcript_does_not_establish_execution_status(self):
        self.db.add_interaction("user", "Do it", {"steps": []})
        self.db.add_interaction("knowledge_source", "unrelated document")
        self.db.add_interaction("assistant", "Done", {"original_query": "Do it"})
        self.assertIn("Done", self.ask("Please show your last answer!")["message"])
        result = self.ask("Did my previous command work?")
        self.assertEqual(result["status"], "memory_incomplete")
        self.assertFalse(result["success"])

    def test_status_only_turn_supplies_an_outcome_without_inventing_a_reply(self):
        store.save_interaction("try again", [], {"status": "timeout"}, source="text")
        self.assertIn("timeout", self.ask("Did my last command work?")["message"])
        self.assertEqual(self.ask("What was your last reply?")["status"], "memory_incomplete")

    def test_orphan_and_unrelated_legacy_replies_are_not_attributed(self):
        self.db.add_interaction("user", "new request")
        self.db.add_interaction("assistant", "other reply", {"original_query": "different request"})
        self.assertEqual(self.ask("What was your previous answer?")["status"], "memory_incomplete")
        store.save_interaction("newer request", [], {}, source="voice")
        store.save_interaction("", [], {"message": "orphan"}, source="voice")
        self.assertEqual(self.ask("What was your previous answer?")["status"], "memory_incomplete")

    def test_late_read_cannot_publish_history_after_stop(self):
        from threading import Event
        from core.command_control import command_scope

        stopped = Event()

        def interrupted_read():
            stopped.set()
            return {"request": "private transcript", "reply": None, "status": None}

        with command_scope(stopped), patch.object(self.db, "latest_conversation_turn", interrupted_read):
            result = self.ask("What did I just ask?")
        self.assertFalse(result["success"])
        self.assertNotIn("private transcript", str(result))
        self.assertNotIn("private transcript", str(self.speech.call_args))

    def test_worker_failure_reaches_display_and_persisted_outcome(self):
        with (
            patch("core.app.execute_action", side_effect=RuntimeError("private provider detail")),
            patch("core.app.learn_from_interaction"),
        ):
            result = self.ask("Close Notepad")
        self.assertEqual(result["status"], "error")
        self.assertNotIn("private provider detail", str(result))
        recalled = self.ask("Did my previous request work?")
        self.assertIn("error", recalled["message"])
        self.assertIn(result["message"], recalled["message"])

    def test_both_rows_rollback_when_reply_cannot_be_written(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""CREATE TRIGGER fail_reply BEFORE INSERT ON interactions
                            WHEN NEW.role = 'assistant' BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            store.save_interaction("question", [], {"message": "answer"})
        self.assertEqual(self.db.get_recent_history(), [])
        self.slots.acquire.assert_not_called()

    def test_only_standalone_queries_match(self):
        for text in ["repeat my last command", "what did I ask and open it",
                     'type "what was my last command?"', "show my last command then close it"]:
            with self.subTest(text=text):
                self.assertIsNone(recall_subject(text))
