"""Clipboard permissions, sensitive items and cancellation with synthetic input."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from core.action_policy import ActionApprovalManager, check_action
from core.command_control import command_scope
from memory.database import MemoryDB
from triggers import clipboard_monitor as clipboard
from utils.events import EventBus


class ClipboardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(clipboard, ENABLE_CLIPBOARD_MONITOR=True,
                                         ALLOW_CLOUD_CLIPBOARD=True, REMEMBER_CLIPBOARD=True))
        self.bus = Mock()
        self.monitor = clipboard.ClipboardMonitor(self.bus)
        self.permission = self.enterContext(patch.object(clipboard, "check_action", return_value=None))
        self.provider = self.enterContext(patch.object(clipboard, "query_ai", return_value="A brief summary."))
        self.text = "Here is a paragraph about forests. " * 20

    def test_likely_credentials_including_beyond_prefix_block_all_sinks(self):
        with patch.object(clipboard, "log_observation") as store:
            for secret in (
                "API_KEY = 'synthetic-canary'", '"password"=dummy',
                "Authorization: Bearer fixture", "-----BEGIN OPENSSH PRIVATE KEY-----",
                "https://example.org/?access_token=fixture", "https://person:secret@example.org/",
                "sk-test-fixture-value-12345", "ghp_fixture111111111", "eyJtest.abc.def",
            ):
                with self.subTest(kind=secret[:5]):
                    self.monitor._analyze(self.text * 2 + secret)
            self.provider.assert_not_called()
            self.permission.assert_not_called()
            store.assert_not_called()
            self.bus.emit.assert_not_called()

    def test_only_explicit_local_opt_in_writes_bounded_observation(self):
        with tempfile.TemporaryDirectory() as folder:
            db = MemoryDB(str(Path(folder) / "memory.db"))
            with patch("memory.memory_store._DB", db), patch.object(clipboard, "ALLOW_CLOUD_CLIPBOARD", False):
                with patch.object(clipboard, "ENABLE_CLIPBOARD_MONITOR", False):
                    self.monitor._analyze(self.text)
                with patch.object(clipboard, "REMEMBER_CLIPBOARD", False):
                    self.monitor._analyze(self.text)
                self.monitor._analyze(self.text)
            with closing(sqlite3.connect(db.db_path)) as conn:
                self.assertEqual(conn.execute("SELECT kind, target FROM observations").fetchall(),
                                 [("clipboard_audit", self.text[:200])])
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM interactions").fetchone(), (0,))
        self.permission.assert_not_called()
        self.provider.assert_not_called()

    def test_exact_preview_precedes_cloud_request_and_refusal_blocks_it(self):
        with patch.object(clipboard, "REMEMBER_CLIPBOARD", False), patch.object(clipboard, "log_observation") as store:
            for text in ("https://example.org/document", "def parse(): pass", self.text * 2):
                with self.subTest(sample=text[:4]):
                    self.permission.return_value = {"success": False}
                    self.monitor._analyze(text)
                    self.provider.assert_not_called()
                    self.permission.return_value = None
                    self.monitor._analyze(text)
                    self.assertEqual(self.permission.call_args.args[0], "share_clipboard")
                    excerpt, = self.permission.call_args.args[1].values()
                    self.assertEqual(excerpt, text.strip()[:1000])
                    self.assertEqual(self.provider.call_args.args[0], excerpt)
                    self.provider.reset_mock()
            store.assert_not_called()
        self.assertNotIn(self.text, str(self.bus.emit.call_args_list))

    def test_stop_dismisses_pending_permission_and_skips_provider(self):
        bus = EventBus()
        manager = ActionApprovalManager()
        manager.configure(bus)
        manager.set_ui_ready(True)
        requested = threading.Event()
        closed = threading.Event()
        bus.subscribe("action_approval_requested", lambda _: requested.set())
        bus.subscribe("action_approval_closed", lambda _: closed.set())

        def process():
            with command_scope(self.monitor._stop):
                self.monitor._analyze("https://example.org")

        with patch("core.action_policy.get_action_approvals", return_value=manager), patch.object(
            clipboard, "check_action", wraps=check_action
        ):
            worker = threading.Thread(target=process, daemon=True)
            worker.start()
            try:
                self.assertTrue(requested.wait(2))
                self.monitor.stop()
                self.assertTrue(closed.wait(2))
            finally:
                manager.cancel_all()
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.provider.assert_not_called()

    def test_clipboard_handle_closes_on_failed_read(self):
        windows = Mock()
        windows.GetClipboardData.side_effect = OSError("transient")
        with patch.dict(sys.modules, win32clipboard=windows), self.assertRaises(OSError):
            self.monitor._read()
        windows.CloseClipboard.assert_called_once()

    def test_disabled_monitor_and_no_permissions_start_no_thread(self):
        with patch.object(clipboard.threading, "Thread") as thread:
            with patch.object(clipboard, "ENABLE_CLIPBOARD_MONITOR", False):
                self.monitor.start()
            with patch.multiple(clipboard, ALLOW_CLOUD_CLIPBOARD=False, REMEMBER_CLIPBOARD=False):
                self.monitor.start()
            thread.assert_not_called()

    def test_stop_during_analysis_discards_late_answer(self):
        def answer(*args):
            self.monitor.stop()
            return "Late answer"

        self.provider.side_effect = answer
        self.monitor._analyze("https://example.org")
        self.bus.emit.assert_not_called()
