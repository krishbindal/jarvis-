"""Exercise worker-to-Qt confirmation and dismissal with real offscreen widgets."""
import importlib.util
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from core.action_policy import get_action_approvals
from utils.events import EventBus


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "requires Qt")
class ApprovalDialogTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.main_window import JarvisWindow

        self.app = QApplication.instance() or QApplication([])
        self.app.setQuitOnLastWindowClosed(False)
        self.bus = EventBus()
        self.manager = get_action_approvals()
        self.manager.configure(self.bus)
        self.window = JarvisWindow(self.bus)
        self.decisions = []
        self.workers = []

    def tearDown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        self.window.close()
        for worker in self.workers:
            worker.join(timeout=2)
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.manager.configure(None)

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def request(self, operation=None):
        if operation is None:
            operation = lambda: self.manager.request("delete_file", "fixture.txt")
        worker = threading.Thread(target=lambda: self.decisions.append(operation()))
        self.workers.append(worker)
        worker.start()
        self.wait_for(lambda: bool(self.window._approval_boxes))
        return next(iter(self.window._approval_boxes.values()))

    def test_real_buttons_gate_deletion_of_a_temporary_file(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with tempfile.TemporaryDirectory() as folder, patch(
            "executor.system_executor.SAFE_DIRECTORIES", [folder]
        ):
            fixture = Path(folder, "fixture.txt")
            fixture.write_text("local acceptance fixture", encoding="utf-8")

            def delete_fixture():
                return execute_action("delete_file", str(fixture))

            for number, (button, expected) in enumerate([
                (QMessageBox.StandardButton.No, False), (QMessageBox.StandardButton.Yes, True),
            ], start=1):
                box = self.request(delete_fixture)
                self.assertIn(str(fixture), box.text())
                self.assertEqual(box.defaultButton(), box.button(QMessageBox.StandardButton.No))
                self.assertTrue(fixture.is_file())
                box.button(button).click()
                self.wait_for(lambda: len(self.decisions) == number)
                self.assertIs(self.decisions[-1]["success"], expected)
                self.assertIs(fixture.exists(), not expected)

    def test_expiration_dismisses_visible_dialog(self):
        with patch("core.action_policy.APPROVAL_TIMEOUT_S", 0.5):
            self.request()
            self.wait_for(lambda: self.decisions and not self.window._approval_boxes)
        self.assertEqual(self.decisions, [False])

    def test_window_close_denies_pending_request(self):
        self.request()
        self.window.close()
        self.wait_for(lambda: bool(self.decisions))
        self.assertEqual(self.decisions, [False])
        self.assertFalse(self.window._approval_boxes)
