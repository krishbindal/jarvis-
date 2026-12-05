"""Background vision lifecycle tests with synthetic observations."""
from queue import Queue
import threading
import unittest
from unittest.mock import patch

from PIL import Image
from brain.screen_observation import ScreenUnavailable
from brain.vision_provider import NO_VISUAL_CONTEXT, VisionProvider, get_vision_provider
from utils.events import EventBus


class VisionLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("config.ALLOW_CLOUD_VISION", True))
        self.enterContext(patch("config.GEMINI_API_KEY", "fixture"))

    def test_stopped_worker_cannot_capture_on_restart(self):
        seen = Queue()
        def record(*_args, **_kwargs):
            seen.put(threading.current_thread())
            return "Fixture observation"

        provider = VisionProvider(interval=60)
        with patch("brain.vision_provider._STARTUP_DELAY", 0.1), patch("brain.vision_provider.observe_screen", side_effect=record):
            try:
                provider.start()
                original = provider._thread
                provider.stop()
                provider.start()
                replacement = provider._thread
                self.assertIsNot(original, replacement)
                worker = seen.get(timeout=9)
                self.assertIs(worker, replacement, "The stopped worker captured in the new session")
                self.assertFalse(original.is_alive())
            finally:
                provider.stop()

    def test_stop_invalidates_capture_even_if_clock_readings_repeat(self):
        entered, release = threading.Event(), threading.Event()
        first_result = Queue()
        provider = VisionProvider()

        def capture(*_args, **_kwargs):
            if threading.current_thread() is old:
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("fixture timed out")
                return "Old screen"
            return "New screen"

        old = threading.Thread(target=lambda: first_result.put(provider.capture_now()))
        with patch("brain.vision_provider.time.monotonic", return_value=100), patch(
            "brain.vision_provider.observe_screen", side_effect=capture
        ):
            old.start()
            try:
                self.assertTrue(entered.wait(2))
                provider.stop()
                self.assertEqual(provider.last_summary, NO_VISUAL_CONTEXT)
                self.assertEqual(provider.capture_now(), "New screen")
            finally:
                release.set()
                old.join(2)
            self.assertFalse(old.is_alive())
            self.assertEqual(provider.last_summary, "New screen")
            self.assertNotEqual(first_result.get(timeout=1), "Old screen")

    def test_stop_during_pixel_capture_discards_frame_before_transport(self):
        provider = VisionProvider(interval=60)
        capturing, release = threading.Event(), threading.Event()
        def capture():
            capturing.set()
            if not release.wait(4):
                raise RuntimeError("fixture timed out")
            return Image.new("RGB", (1, 1))

        with (
            patch("brain.vision_provider._STARTUP_DELAY", 0),
            patch("brain.screen_observation.capture_desktop", side_effect=capture),
            patch("brain.screen_observation.generate_content") as upload,
        ):
            provider.start()
            try:
                self.assertTrue(capturing.wait(2))
                end_of_run = provider._run
                worker = provider._thread
                stopper = threading.Thread(target=provider.stop)
                stopper.start()
                self.assertTrue(end_of_run.wait(2))
                release.set()
                stopper.join(3)
                worker.join(1)
                self.assertFalse(worker.is_alive())
                self.assertIsNone(provider._thread)
                self.assertEqual(provider.last_summary, NO_VISUAL_CONTEXT)
                upload.assert_not_called()
            finally:
                release.set()
                provider.stop()

    def test_restart_during_transport_uses_one_worker_and_drops_old_result(self):
        provider = VisionProvider(interval=60)
        first, release, second = threading.Event(), threading.Event(), threading.Event()
        calls = []
        def observe(*_args, **_kwargs):
            calls.append(threading.current_thread())
            if len(calls) == 1:
                first.set()
                if not release.wait(4):
                    raise RuntimeError("fixture timed out")
                return "Obsolete response"
            second.set()
            return "Replacement response"

        with patch("brain.vision_provider._STARTUP_DELAY", 0), patch("brain.vision_provider.observe_screen", side_effect=observe):
            provider.start()
            try:
                self.assertTrue(first.wait(2))
                old_run = provider._run
                worker = provider._thread
                stopper = threading.Thread(target=provider.stop)
                stopper.start()
                self.assertTrue(old_run.wait(2))
                for _ in range(3):
                    provider.start()
                self.assertIs(provider._thread, worker)
                self.assertEqual(provider.last_summary, NO_VISUAL_CONTEXT)
                release.set()
                self.assertTrue(second.wait(2))
                stopper.join(2)
                self.assertEqual(calls, [worker, worker])
            finally:
                release.set()
                provider.stop()

    def test_five_failed_observations_use_an_interruptible_backoff(self):
        provider = VisionProvider(interval=0.001)
        run = threading.Event()
        waits = []
        def wait(seconds):
            waits.append(seconds)
            return seconds == 300
        with (
            patch.object(run, "wait", side_effect=wait),
            patch("brain.vision_provider.observe_screen", side_effect=ScreenUnavailable("No fresh pixels")) as observe,
            patch("utils.resource_manager.ResourceManager.get_throttle_level", return_value=1),
        ):
            provider._loop(run)
        self.assertEqual(observe.call_count, 5)
        self.assertEqual(waits, [5, 0.001, 0.001, 0.001, 0.001, 300])

    def test_late_event_bus_binding_and_replacement(self):
        first, second = EventBus(), EventBus()
        with patch("brain.vision_provider._provider", None):
            provider = get_vision_provider()
            with patch.object(provider, "stop") as stop:
                self.assertIs(get_vision_provider(first), provider)
                self.assertIs(get_vision_provider(second), provider)
                self.assertIs(get_vision_provider(second), provider)
                first.emit("system_shutdown")
                stop.assert_not_called()
                second.emit("system_shutdown")
                stop.assert_called_once()
