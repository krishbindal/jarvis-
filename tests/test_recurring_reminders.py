"""Exercise interval scheduling against real, isolated SQLite databases."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from core.direct_requests import direct_request, execute_direct
from memory import dashboard_reminders as reminders, personality
from memory.database import MemoryDB


class RecurringTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = str(Path(folder) / "test.db")
        self.enterContext(patch.object(personality, "DB_PATH", self.path))
        self.approve = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))
        self.now = self.enterContext(patch("memory.dashboard_reminders.time.time", return_value=1700000000))
        MemoryDB(self.path)

    def ask(self, text):
        return execute_direct(direct_request(text), "text", None)

    def test_skips_missed_intervals_once_and_keeps_cadence(self):
        self.assertTrue(self.ask("Save reminder every 1 minute to stand")["success"])
        self.assertIn("until cancelled", self.approve.call_args.args[1].summary)
        self.now.return_value += 605
        MemoryDB(self.path)
        alerts, wait = reminders.claim_due()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(wait, 55)
        self.assertEqual(reminders.claim_due(), ([], 55))
        self.now.return_value += 55
        self.assertEqual(len(reminders.claim_due()[0]), 1)
        self.assertTrue(self.ask("Cancel saved reminder #1")["success"])
        self.assertEqual(reminders.claim_due(), ([], None))

    def test_pause_and_resume_survive_restart(self):
        self.ask("Save reminder every 1 minute to stretch")
        self.assertTrue(self.ask("pause saved reminder 1")["success"])
        self.now.return_value += 200
        MemoryDB(self.path)
        self.assertIn("paused", self.ask("List saved reminders")["message"])
        self.assertEqual(reminders.claim_due(), ([], None))
        self.assertTrue(self.ask("resume saved reminder 1")["success"])
        self.assertEqual(reminders.claim_due(), ([], 60))
        self.now.return_value += 60
        self.assertEqual(len(reminders.claim_due()[0]), 1)

    def test_unapproved_and_short_intervals_do_not_create_records(self):
        for amount in ("0 hours", "59 seconds", "8 days"):
            self.assertFalse(self.ask(f"Save reminder every {amount} to read")["success"])
        self.approve.assert_not_called()
        self.approve.return_value = False
        self.assertFalse(self.ask("Save reminder every 60 seconds to read")["success"])
        self.assertEqual(reminders.claim_due(), ([], None))

    def test_migrates_previous_schema_once_without_repeating_old_entries(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE dashboard_reminders")
            db.execute("CREATE TABLE dashboard_reminders(id INTEGER PRIMARY KEY, due REAL, message TEXT)")
            db.execute("INSERT INTO dashboard_reminders VALUES(1, ?, 'old event')", (self.now.return_value,))
        MemoryDB(self.path)
        MemoryDB(self.path)
        self.assertFalse(self.ask("pause saved reminder 1")["success"])
        self.assertIn("old event", reminders.claim_due()[0][0])
        self.assertEqual(reminders.claim_due(), ([], None))
