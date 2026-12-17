"""Only simulated devices and documents in temporary directories."""
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from core.action_policy import get_action_approvals
from core.command_control import command_scope
from skills.skill_camera import capture_photo
from skills.skill_converter import convert_word_to_pdf


class LocalMediaTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("pathlib.Path.home", return_value=self.home))
        self.enterContext(patch("config.ALLOW_LOCAL_CAMERA", True))
        self.enterContext(patch("executor.system_executor.ALLOW_UNRESTRICTED_FS", False))
        self.enterContext(patch("executor.system_executor.SAFE_DIRECTORIES", [str(self.home)]))
        self.cv, self.word = Mock(), Mock()
        self.enterContext(patch.dict(sys.modules, cv2=self.cv, docx2pdf=self.word))
        self.device = self.cv.VideoCapture.return_value
        self.device.read.return_value = (True, object())
        self.source = self.home / "Sample.docx"
        self.source.touch()
        self.jpg = self.home / "Pictures" / "JARVIS" / "photo.jpg"
        self.pdf = self.source.with_suffix(".pdf")

    def test_headless_cannot_open_hardware_or_word(self):
        self.assertEqual(capture_photo()["status"], "approval_required")
        self.assertEqual(convert_word_to_pdf(str(self.source))["status"], "approval_required")
        self.cv.VideoCapture.assert_not_called()
        self.word.convert.assert_not_called()
        self.assertFalse(self.jpg.parent.exists())

    def test_camera_requires_opt_in_and_single_safe_name(self):
        with patch("config.ALLOW_LOCAL_CAMERA", False):
            self.assertEqual(capture_photo()["status"], "disabled")
        for name in ("../x.jpg", "NUL.jpg", "hidden.py", "/photo.jpg", "a:b.jpg", "a\\photo.jpg"):
            self.assertEqual(capture_photo(name)["status"], "invalid_name")
        self.cv.VideoCapture.assert_not_called()

    def test_approved_preview_maps_to_one_verified_jpeg(self):
        def write(path, frame):
            Image.new("RGB", (8, 8)).save(path)
            return True
        self.cv.imwrite.side_effect = write
        with patch.object(get_action_approvals(), "request", return_value=True) as ask:
            self.assertTrue(capture_photo("photo.jpg")["success"])
            self.assertEqual(capture_photo("photo.jpg")["status"], "exists")
        self.assertEqual(ask.call_args.args[1]["Save as"], str(self.jpg))
        ask.assert_called_once()
        self.device.release.assert_called_once()
        self.assertEqual(list(self.jpg.parent.iterdir()), [self.jpg])

    def test_camera_release_on_driver_error_and_stop_before_save(self):
        self.device.read.side_effect = RuntimeError("device")
        with patch.object(get_action_approvals(), "request", return_value=True):
            self.assertFalse(capture_photo("photo.jpg")["success"])
            stop = threading.Event()
            self.device.read.side_effect = lambda: stop.set() or (True, object())
            with command_scope(stop):
                self.assertEqual(capture_photo("photo.jpg")["status"], "cancelled")
        self.assertEqual(self.device.release.call_count, 2)
        self.cv.imwrite.assert_not_called()
        self.assertFalse(self.jpg.exists())

    def test_failed_or_invalid_encoder_does_not_publish(self):
        with patch.object(get_action_approvals(), "request", return_value=True):
            self.cv.imwrite.return_value = False
            self.assertEqual(capture_photo("photo.jpg")["status"], "write_failed")
            self.cv.imwrite.side_effect = lambda path, _: Path(path).write_bytes(b"invalid")
            self.assertFalse(capture_photo("photo.jpg")["success"])
        self.assertFalse(self.jpg.exists())

    def test_word_needs_new_pdf_and_will_not_overwrite(self):
        with patch.object(get_action_approvals(), "request", return_value=True):
            self.assertEqual(convert_word_to_pdf(str(self.source))["status"], "unverified")
            self.word.convert.side_effect = lambda _, path, **kw: Path(path).write_bytes(b"%PDF-1.7")
            self.assertTrue(convert_word_to_pdf(str(self.source))["success"])
            self.assertEqual(convert_word_to_pdf(str(self.source))["status"], "exists")
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-1.7")
        self.assertEqual(self.word.convert.call_count, 2)

    def test_word_rechecks_source_and_destination(self):
        with patch.object(get_action_approvals(), "request", side_effect=lambda *_: self.source.write_text("new")):
            self.assertEqual(convert_word_to_pdf(str(self.source))["status"], "target_changed")
        self.word.convert.assert_not_called()
        def race(_, path, **kw):
            Path(path).write_bytes(b"%PDF-1.7")
            self.pdf.write_bytes(b"other")
        with patch.object(get_action_approvals(), "request", return_value=True):
            self.word.convert.side_effect = race
            self.assertFalse(convert_word_to_pdf(str(self.source))["success"])
        self.assertEqual(self.pdf.read_bytes(), b"other")
