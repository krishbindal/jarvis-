"""Use synthetic pixels and recording providers to check the screen evidence path."""
from contextlib import chdir
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

from brain.autonomy_engine import AutonomyEngine
from brain.screen_observation import ScreenUnavailable, describe_current_screen
from brain.vision_provider import NO_VISUAL_CONTEXT, VisionProvider
from core.app import JarvisApp
from core.command_router import route_command
from core.context_state import ContextState
from skills import code_buddy
from utils.events import EventBus


class ScreenObservationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("config.ALLOW_CLOUD_VISION", True))
        self.enterContext(patch("config.GEMINI_API_KEY", "fixture"))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.folder))

    def test_failed_fresh_capture_never_uploads_an_old_frame(self):
        old = Path("assets/memory/last_screen.png")
        old.parent.mkdir(parents=True)
        Image.new("RGB", (2, 2), (180, 44, 33)).save(old)
        for stamp in (1, None):
            if stamp is None:
                os.utime(old)
            else:
                os.utime(old, (stamp, stamp))
            with (
                self.subTest(timestamp=stamp), patch("core.action_policy.check_action", return_value=None),
                patch("mss.mss", side_effect=OSError("fixture capture failed")),
                patch("brain.screen_observation.generate_content") as upload,
            ):
                outcome = describe_current_screen()
                self.assertFalse(outcome["success"])
                self.assertIn("capture failed", outcome["message"])
                upload.assert_not_called()

    def test_worker_answers_from_current_image_without_persisting_pixels(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context = ContextState()
        app._events = EventBus()
        app._interactions = Mock()
        results = []
        app._events.subscribe("command_result", results.append)
        frame = Image.new("RGB", (3, 2), "blue")
        with (
            patch("core.action_policy.check_action", return_value=None) as permission,
            patch("brain.screen_observation.capture_desktop", return_value=frame),
            patch("brain.screen_observation.generate_content", return_value=SimpleNamespace(text="A blue panel.")) as upload,
            patch.object(app, "_run_automation_flow") as planner,
            patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
        ):
            with self.assertLogs("core.app", level="INFO") as logs:
                app._process_command_threaded({"source": "text", "text": "Describe my screen."})
        self.assertEqual(results[-1]["status"], "description_returned")
        self.assertIn("A blue panel.", results[-1]["message"])
        self.assertNotIn("A blue panel.", "\n".join(logs.output))
        permission.assert_any_call("capture_screen", "Send the current screen to Gemini for description")
        self.assertIs(upload.call_args.kwargs["contents"][1], frame)
        self.assertFalse(list(self.folder.iterdir()))
        planner.assert_not_called()
        self.assertEqual(route_command("take screenshot")["action"], "capture_screen")

    def test_missing_key_or_denial_precedes_pixel_capture(self):
        with patch("brain.screen_observation.capture_desktop") as capture:
            with patch("config.GEMINI_API_KEY", ""):
                self.assertEqual(describe_current_screen()["status"], "unavailable")
            denied = {"success": False, "status": "approval_required", "message": "Denied"}
            with patch("core.action_policy.check_action", return_value=denied):
                self.assertEqual(describe_current_screen(), denied)
            capture.assert_not_called()

    def test_observation_failure_and_expiry_remove_background_context(self):
        provider = VisionProvider(interval=4)
        with patch("brain.vision_provider.time.monotonic", return_value=1) as clock, patch(
            "brain.vision_provider.observe_screen", side_effect=["Screen A", ScreenUnavailable("Capture failed"), "Screen B"]
        ):
            self.assertEqual(provider.capture_now(), "Screen A")
            self.assertEqual(provider.last_summary, "Screen A")
            clock.return_value = 2
            self.assertEqual(provider.capture_now(), "Capture failed")
            self.assertEqual(provider.last_summary, NO_VISUAL_CONTEXT)
            self.assertEqual(provider.capture_now(), "Screen B")
            clock.return_value = 6
            self.assertEqual(provider.last_summary, NO_VISUAL_CONTEXT)

    def test_opted_in_local_snapshot_uses_its_own_frame_and_stores_no_failure_as_memory(self):
        frame = Image.new("RGB", (3, 2), "green")
        with (
            patch("config.ALLOW_LOCAL_SCREEN_SNAPSHOTS", True),
            patch("brain.screen_observation.capture_desktop", return_value=frame) as capture,
            patch("brain.screen_observation.generate_content", return_value=SimpleNamespace(text="An error message.")) as upload,
            patch("brain.autonomy_engine.log_observation") as remember,
        ):
            with patch("config.ALLOW_CLOUD_VISION", False):
                AutonomyEngine._snapshot_worker(None)
                self.assertTrue(Path("assets/memory/photo_memory.png").is_file())
                upload.assert_not_called()
                remember.assert_not_called()
            AutonomyEngine._snapshot_worker(None)
            self.assertIs(upload.call_args.kwargs["contents"][1], frame)
            self.assertEqual(remember.call_args.args[:2], ("visual_memory", "An error message."))
            self.assertEqual(capture.call_count, 2)

    def test_element_coordinates_must_be_on_the_captured_monitor(self):
        provider = VisionProvider()
        monitor = {"width": 3, "height": 2, "left": -3, "top": 4}
        screen = MagicMock()
        screen.monitors = [monitor, monitor]
        screen.grab.return_value = SimpleNamespace(size=(3, 2), bgra=bytes(24))
        with patch("mss.mss") as capture:
            capture.return_value.__enter__.return_value = screen
            for answer, expected in [
                ('{"x":1000,"y":1000}', (-1, 5)),
                ('{"x":0,"y":0}', (-3, 4)),
                ('{"x":500,"y":-1}', None),
                ('{"x":1010,"y":0}', None),
                ('{"x":true,"y":5}', None),
            ]:
                with self.subTest(answer=answer), patch("brain.vision_provider.analyze_image", return_value=answer):
                    self.assertEqual(provider.find_element("submit"), expected)

    def test_code_buddy_reports_unavailable_when_provider_returns_no_description(self):
        with (
            patch("core.action_policy.check_action", return_value=None),
            patch("brain.screen_observation.capture_desktop", return_value=Image.new("RGB", (1, 1))),
            patch("brain.screen_observation.generate_content", return_value=SimpleNamespace(text=" ")),
        ):
            result = code_buddy.execute("Explain this code")
            self.assertFalse(result["success"])
            self.assertEqual(result["status"], "unavailable")
