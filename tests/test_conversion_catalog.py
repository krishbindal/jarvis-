"""Exercise actual files through command parsing, local tools and approval."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from core.action_registry import execute_action
from core.action_policy import needs_approval
from core.command_router import route_command
from core.conversion_catalog import CONVERSION_ACTIONS, output_choices
from executor.conversion_executor import CONVERSION_HANDLERS


class ConversionCatalogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ask = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))
        self.source = self.root / "Jarvis and Friends.png"
        Image.new("RGBA", (20, 15), (255, 0, 0, 0)).save(self.source)

    def run_conversion(self, path, fmt):
        step = route_command(f'Please convert "{path}" to {fmt}')
        self.assertEqual(step["target"], str(path))
        return execute_action(step["action"], step["target"])

    def test_local_round_trip_image_outputs_and_no_overwrite(self):
        original = self.source.read_bytes()
        for fmt in ["JPEG", "bmp", "webp"]:
            if fmt == "webp" and fmt not in output_choices(self.source):
                continue
            with self.subTest(fmt=fmt):
                result = self.run_conversion(self.source, fmt)
                self.assertTrue(result["success"], result)
                with Image.open(result["path"]) as image:
                    self.assertEqual(image.size, (20, 15))
                    self.assertEqual(image.format, fmt.upper())
                    if fmt == "JPEG":
                        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
                restored = self.run_conversion(result["path"], "png")
                self.assertTrue(restored["success"])
                self.assertNotEqual(restored["path"], str(self.source))
                self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(list(self.root.glob(".jarvis-convert-*")))

    def test_conversions_fail_closed_before_read_on_denial_or_changed_source(self):
        self.assertEqual(set(CONVERSION_HANDLERS), CONVERSION_ACTIONS)
        self.ask.return_value = False
        with patch("PIL.Image.open") as read, patch("subprocess.run") as run:
            for action in CONVERSION_ACTIONS:
                self.assertTrue(needs_approval(action))
                self.assertEqual(execute_action(action, str(self.source))["status"], "approval_required")
            self.ask.side_effect = lambda *_: self.source.write_bytes(b"changed")
            self.assertEqual(self.run_conversion(self.source, "jpg")["status"], "target_changed")
            read.assert_not_called()
            run.assert_not_called()

    def test_stop_before_publication_discards_staged_image(self):
        from threading import Event
        from core.command_control import command_scope
        from executor import conversion_executor as executor
        stopped = Event()
        encode = executor._image

        def interrupt(*args):
            result = encode(*args)
            stopped.set()
            return result

        with command_scope(stopped), patch.object(executor, "_image", side_effect=interrupt):
            self.assertEqual(self.run_conversion(self.source, "jpg")["status"], "cancelled")
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_unsupported_format_and_missing_ffmpeg(self):
        result = route_command('convert "clip.wav" to ABC')
        self.assertEqual(result["action"], "unsupported_conversion")
        with patch("shutil.which", return_value=None):
            self.assertEqual(output_choices("clip.wav"), [])
            self.assertIn("FFmpeg is missing", execute_action("conversion_help")["message"])

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt PDF required")
    def test_utf8_document_to_pdf_and_selectable_text_back(self):
        source = self.root / "My Notes.txt"
        source.write_text("First line\n<literal> Test 123", encoding="utf-8")
        pdf = self.run_conversion(source, "PDF")
        self.assertTrue(pdf["success"], pdf)
        result = self.run_conversion(pdf["path"], "text")
        self.assertTrue(result["success"], result)
        self.assertIn("<literal> Test 123", Path(result["path"]).read_text(encoding="utf-8"))
        self.assertNotEqual(str(source), result["path"])
        scan = self.run_conversion(self.source, "pdf")
        self.assertEqual(self.run_conversion(scan["path"], "txt")["status"], "no_text")

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
    def test_picker_only_prefills_without_dispatch(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.main_window import JarvisWindow
        from utils.events import EventBus
        app = QApplication.instance() or QApplication([])
        window = JarvisWindow(EventBus())
        try:
            with (patch("ui.main_window.QFileDialog.getOpenFileName", return_value=(str(self.source), "")),
                  patch("ui.main_window.QInputDialog.getItem", return_value=("JPG", True))):
                window._choose_conversion()
            self.assertEqual(window.command_input.text(), f'Convert "{self.source}" to JPG')
            self.ask.assert_not_called()
            self.assertFalse(self.source.with_suffix(".jpg").exists())
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()
