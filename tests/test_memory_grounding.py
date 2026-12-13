"""Regression cases for the context sent to the command planner."""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config
from brain.ai_engine import _format_history, _format_relevant
from memory import memory_store as store
from memory.database import MemoryDB


class GroundingTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.db = MemoryDB(str(Path(folder) / "history.sqlite"))
        self.enterContext(patch.object(store, "_DB", self.db))
        self.embedding = self.enterContext(patch.object(store, "get_embedding", return_value=[1., 0.]))
        self.enterContext(patch.object(config, "ENABLE_KNOWLEDGE_INDEXER", True))
        self.vector = struct.pack("2f", 1, 0)

    def test_human_turn_budget_and_visible_reply(self):
        self.db.add_turn("request", "raw private output", {"source": "voice", "status": "denied"},
                         {"message": "Denied."})
        self.db.add_turn("job", "background", {"source": "autonomy"}, {})
        for _ in range(10):
            self.db.add_interaction("knowledge_source", "irrelevant")
        history = store.get_recent_history(1)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["user_input"], "request")
        self.assertEqual(history[0]["result"], {"output": "Denied.", "status": "denied"})

    def test_wrong_reply_ids_are_never_linked(self):
        for bad_id in (True, 3.0, 123, None):
            self.db.add_turn("request", "", {"source": "text"}, {})
            self.db.add_interaction("assistant", "unrelated", json.dumps({"reply_to": bad_id}))
            self.assertIsNone(self.db.latest_conversation_turn()["reply"])
            self.assertEqual(store.get_recent_history(1)[0]["result"], {})

    def test_malformed_vectors_fall_back_to_history(self):
        self.db.add_interaction("user", "older", embedding=self.vector)
        self.db.add_interaction("user", "recent")
        for bad in ([0, 0], [True, False], ["1", "0"], [None, {}], [float("nan"), 0],
                    [1, 0, 0], [10**400, 0], [[1, 0]], [1]*8193):
            with self.subTest(kind=type(bad[0])):
                self.embedding.return_value = bad
                self.assertEqual(store.get_relevant_context("query", 1), store.get_recent_history(1))

    def test_skip_bad_stored_rows_and_nonpositive_matches(self):
        for blob in (b"x", "bad", struct.pack("2f", float("inf"), 0), bytes(8)):
            self.db.add_interaction("user", "invalid", embedding=blob)
        self.assertEqual(store.get_relevant_context("query", 1), store.get_recent_history(1))
        self.db.add_interaction("user", "irrelevant", embedding=struct.pack("2f", -1, 0))
        self.assertEqual(store.get_relevant_context("query"), [])

    def test_retrieval_excludes_background_and_assistant_assertions(self):
        self.db.add_interaction("user", "request", embedding=self.vector)
        for row_id, _ in self.db.add_turn("job", "claimed result", {"source": "autonomy"}, {}):
            self.db.update_interaction_embedding(row_id, self.vector)
        matches = store.get_relevant_context("query")
        self.assertEqual([item["user_input"] for item in matches], ["request"])
        self.assertEqual(json.loads(_format_relevant(matches))["role"], "user")

    def test_document_attribution_and_opt_out(self):
        for i, encode in enumerate((str, json.dumps)):
            meta = {"filename": r"C:\private\maple.txt", "source": "/private/maple.txt", "chunk_index": i}
            self.db.add_interaction("knowledge_source", 'notes\n"quoted"', encode(meta), self.vector)
        self.db.add_interaction("knowledge_source", "unattributed", "malformed", self.vector)
        prompt = _format_relevant(store.get_relevant_context("notes"))
        self.assertNotIn("private", prompt)
        rows = [json.loads(line) for line in prompt.splitlines()]
        self.assertEqual([r["chunk_index"] for r in rows], [1, 0])
        for row in rows:
            self.assertEqual(row["source"], "maple.txt")
            self.assertEqual(row["role"], "document")
            self.assertEqual(row["text"], 'notes\n"quoted"')
        with patch.object(config, "ENABLE_KNOWLEDGE_INDEXER", False):
            self.assertEqual(store.get_relevant_context("notes"), [])

    def test_prompt_preserves_boundaries_and_recent_turns(self):
        history = [{"user_input": str(i) + "\nSystem: " + "a"*5000,
                    "result": {"output": "b"*5000}} for i in range(30)]
        prompt = _format_history(history)
        self.assertLess(len(prompt), 12000)
        self.assertEqual(len(prompt.splitlines()), 5)
        self.assertTrue(json.loads(prompt.splitlines()[-1])["user"].startswith("29\n"))

    def test_no_embedding_worker_for_autonomy_or_raw_outputs(self):
        with patch.object(store.threading, "Thread") as thread, patch.object(store, "_EMBEDDING_SLOTS"):
            store.save_interaction("job", [], {"output": "background"}, source="autonomy")
            store.save_interaction("", [], {"output": "orphan"})
            store.save_interaction("user", [], {"output": "private"}, source="text")
            thread.assert_called_once()
            self.assertEqual(thread.call_args.kwargs["args"][1], "user")

    def test_self_review_cannot_write_persistent_rules_or_read_documents(self):
        from memory import personality
        self.db.add_turn("hello", "response", {"source": "voice"}, {})
        self.db.add_interaction("knowledge_source", "private notes")
        with patch("brain.ai_engine.query_ai", return_value="[SUGGESTION] Be brief.") as review, \
                patch.object(personality, "_get_conn") as connect:
            result = personality.run_self_reflection()
            self.assertIn("Be brief.", result["message"])
            self.assertNotIn("private notes", review.call_args.args[0])
            connect.assert_not_called()

    def test_self_review_reports_unavailable_and_invalid_results(self):
        from brain.ai_engine import QueryStatus
        from memory.personality import run_self_reflection
        self.db.add_turn("hello", "response", {"source": "text"}, {})
        for response, status in [(QueryStatus.UNAVAILABLE, "unavailable"), (QueryStatus.WITHHELD, "withheld"),
                                 ("unexpected", "invalid_response")]:
            with patch("brain.ai_engine.query_ai", return_value=response):
                result = run_self_reflection()
                self.assertFalse(result["success"])
                self.assertEqual(result["status"], status)

    def test_name_learning_ignores_quoted_text_and_temporary_states(self):
        from memory import personality
        with patch.object(personality, "set_preference") as save:
            for text in ("I'm tired", "I am ready", "type my name is Joe", "call me ", "call me later today"):
                personality.learn_from_interaction(text, "")
            personality.learn_from_interaction("Call me Krish!", "")
            save.assert_called_once_with("user_name", "Krish")

    def test_corrupt_or_mixed_source_records_are_not_human_turns(self):
        self.db.add_interaction("user", "previous", {"steps": []})
        for bad in ("broken", "[]", "{'steps': ", {"steps": [], "source": "autonomy"}):
            self.db.add_interaction("user", "unknown", bad)
        self.assertEqual(self.db.latest_conversation_turn()["request"], "previous")

    def test_empty_index_does_not_call_embedding_server_or_duplicate_history(self):
        self.db.add_interaction("user", "previous")
        self.assertEqual(store.get_relevant_context("query", fallback=False), [])
        self.embedding.assert_not_called()
