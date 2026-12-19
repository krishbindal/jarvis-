"""Exercise the page selector from dashboard input through isolated PDF extraction."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from core.action_registry import execute_action
from core.app import JarvisApp
from core.command_router import route_command
from core.context_state import ContextState
from executor.pdf_text_worker import parse_pages
from utils.events import EventBus


class PdfPageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "Jarvis and Friends.PDF"
        self.source.touch()
        self.ask = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))

    def test_document_order_dedup_and_bounds(self):
        self.assertEqual(parse_pages("5, 1, 2 - 4, 2, 3-5", 5), [0, 1, 2, 3, 4])
        self.assertEqual(parse_pages("300"), [299])
        for bad in ("", "0", "-1", "4-1", "2-", "1,,3", "1,", "1 to 3", "301", "1-301",
                    "1\n", "1 2", "x", "1," * 130 + "2", [], None, 3):
            with self.subTest(bad=bad), patch("subprocess.run") as worker:
                result = execute_action("convert_to_txt", str(self.source), {"pages": bad})
                self.assertEqual(result["status"], "invalid_pages")
                worker.assert_not_called()
        self.ask.assert_not_called()

    def test_bad_request_stays_local_and_cannot_convert_entire_file(self):
        for command in ["extract pages", "extract page two from notes.pdf", "extract pages 2 from a.txt",
                        "extract pages 1-5 from a.pdf to PDF", "extract pages 1 from a.pdf to email"]:
            self.assertEqual(route_command(command)["action"], "clarify", command)

    def test_approval_includes_source_and_pages_and_denial_prevents_read(self):
        step = route_command(f'Please extract pages 4, 1-2 from "{self.source}" to TXT')
        self.assertEqual(step["target"], str(self.source))
        self.ask.return_value = False
        with patch("subprocess.run") as worker:
            result = execute_action(step["action"], step["target"], step["extra"])
            self.assertEqual(result["status"], "approval_required")
            worker.assert_not_called()
        details = self.ask.call_args.args[1]
        self.assertEqual(details["Source"], str(self.source))
        self.assertEqual(details["Pages"], "4,1-2")

    def test_protected_document_and_output_names_are_rejected(self):
        for name, fmt in [("Credentials.PDF", "txt"), ("Passwords.txt", "pdf"), ("password.pdf", "txt")]:
            sensitive = self.root / name
            sensitive.touch()
            result = execute_action("convert_to_" + fmt, str(sensitive))
            self.assertEqual(result["status"], "denied")
        self.ask.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires Qt PDF")
    def test_page_picker_only_prefills_a_valid_selection(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.main_window import JarvisWindow
        qt = QApplication.instance() or QApplication([])
        window = JarvisWindow(EventBus())
        try:
            with (patch("ui.main_window.QFileDialog.getOpenFileName", return_value=(str(self.source), "")),
                  patch("ui.main_window.QInputDialog.getItem", return_value=("TXT (selected pages)", True)) as fmt,
                  patch("ui.main_window.QInputDialog.getText", side_effect=[("1", False), ("5-1", True), ("1,3", True)])):
                window._choose_conversion()
                self.assertIn("TXT (selected pages)", fmt.call_args.args[3])
                self.assertEqual(window.command_input.text(), "")
                window._choose_conversion()
                self.assertEqual(window.command_input.text(), "")
                window._choose_conversion()
                self.assertEqual(window.command_input.text(), f'Extract pages 1,3 from "{self.source}" to TXT')
                self.ask.assert_not_called()
        finally:
            window.close()
            window.deleteLater()
            qt.processEvents()

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires Qt PDF")
    def test_dashboard_extracts_only_selected_pages_and_publishes_no_partial_range(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QPainter, QPdfWriter
        from PySide6.QtWidgets import QApplication
        qt = QApplication.instance() or QApplication([])
        writer = QPdfWriter(str(self.source))
        painter = QPainter(writer)
        for index, word in enumerate(("Alpha", "Bravo", "Charlie", "Delta")):
            if index:
                self.assertTrue(writer.newPage())
            painter.drawText(300, 500, word)
        painter.end()
        del painter, writer
        original = self.source.read_bytes()
        existing = self.source.with_suffix(".txt")
        existing.write_text("keep", encoding="utf-8")
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._events, app._interactions = ContextState(), EventBus(), Mock()
        answers = []
        app._events.subscribe("command_result", answers.append)
        with (patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
              patch.object(app, "_run_automation_flow") as planner):
            for spec, status in [("4,2-3,3", "file_created"), ("1,4-5", "invalid_pages")]:
                app._process_command_threaded({"text": f'Extract pages {spec} from "{self.source}"', "source": "text"})
                self.assertEqual(answers[-1]["status"], status, answers)
            planner.assert_not_called()
        result = Path(answers[0]["exec_result"]["path"])
        text = result.read_text(encoding="utf-8")
        self.assertEqual(text.split(), ["Bravo", "Charlie", "Delta"])
        self.assertTrue(text.startswith("Bravo"))
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.source, existing, result})
        self.assertIsNotNone(qt)
