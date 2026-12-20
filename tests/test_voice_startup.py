"""Desktop activation and microphone capture have separate lifetimes."""
import importlib.util
import os
import threading
import time
import unittest
from unittest.mock import Mock, patch

from core.app import JarvisApp
from triggers.clap_detector import ClapDetector
from utils.events import EventBus
from voice import voice_input as voice


def controller():
    app = JarvisApp.__new__(JarvisApp)
    app._events = EventBus()
    app._activation_event = threading.Event()
    app._clap_detector = Mock()
    app._wake_word = None
    app._start_cinematic_sequence = Mock()
    app._shutdown = Mock()
    return app


class VoiceStartupTests(unittest.TestCase):
    def test_starting_dashboard_never_requests_a_voice_command(self):
        app = controller()
        app.auto_start = True
        wakes = Mock()
        app._events.subscribe("jarvis_wake", wakes)
        app.run()
        app._start_cinematic_sequence.assert_called_once()
        wakes.assert_not_called()

    def test_failed_clap_stream_closes_and_reports_failure(self):
        sound = Mock()
        stream = sound.InputStream.return_value
        stream.start.side_effect = OSError("unavailable")
        with patch.dict("sys.modules", {"sounddevice": sound}):
            self.assertIs(ClapDetector().start(), False)
        stream.close.assert_called_once()

    def test_failed_clap_does_not_wait_forever(self):
        app = controller()
        app.auto_start = False
        app._clap_detector.start.return_value = False
        with patch.object(app._activation_event, "wait", side_effect=AssertionError("unexpected wait")):
            app.run()
        app._start_cinematic_sequence.assert_called_once()

    def test_disconnected_clap_input_releases_stream_before_ui(self):
        app = controller()
        app.auto_start = False
        app._clap_detector.start.return_value = True
        app._clap_detector.active.return_value = False
        app._start_cinematic_sequence.side_effect = lambda: app._clap_detector.stop.assert_called_once()
        with patch.object(app._activation_event, "wait", return_value=False) as wait:
            app.run()
            wait.assert_called_once_with(timeout=0.5)
        app._start_cinematic_sequence.assert_called_once()

    def test_missing_backend_reports_unavailable_and_cannot_capture(self):
        bus = EventBus()
        states = []
        bus.subscribe("voice_state", states.append)
        with patch.object(voice, "Model", None), patch.object(voice, "sd", None):
            listener = voice.VoiceListener(bus)
            listener.start()
            bus.emit("jarvis_wake", {"source": "app_internal"})
        self.assertFalse(listener._listening_for_command)
        self.assertFalse(states[-1]["available"])
        self.assertIn("unavailable", states[-1]["label"].lower())

    def test_stream_loss_disables_talk_and_clears_the_existing_clip(self):
        bus = EventBus()
        statuses = []
        bus.subscribe("voice_state", statuses.append)
        with patch.object(voice, "Model", None), patch.object(voice, "sd") as audio:
            listener = voice.VoiceListener(bus)
            listener.model = listener.rec = Mock()
            listener._running = True
            def disconnected(_):
                bus.emit("jarvis_wake", {"source": "app_internal"})
                listener._audio_buffer.write(b"private")
                raise OSError("private device details")
            audio.sleep.side_effect = disconnected
            listener._run()
        self.assertTrue(any(s["available"] for s in statuses))
        self.assertFalse(statuses[-1]["available"])
        self.assertNotIn("private", str(statuses))
        self.assertFalse(listener._listening_for_command)
        self.assertFalse(listener._audio_buffer.getvalue())


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class VoiceDashboardTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.main_window import JarvisWindow
        self.app = QApplication.instance() or QApplication([])
        self.app.setQuitOnLastWindowClosed(False)
        self.bus = EventBus()
        self.window = JarvisWindow(self.bus)
        self.window.show()
        self.app.processEvents()
        with patch.object(voice, "Model", None):
            self.listener = voice.VoiceListener(self.bus)
        self.listener.rec = Mock()
        self.enterContext(patch.object(voice.config, "ALLOW_CLOUD_STT", True))
        self.enterContext(patch.object(voice.config, "GROQ_API_KEY", "fixture"))
        self.post = self.enterContext(patch.object(voice.requests, "post"))
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = {"text": "open calculator"}

    def tearDown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        self.listener.stop()
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_failed_default_offers_inputs_and_only_opens_selected_wasapi_on_retry(self):
        class PortAudioError(Exception):
            pass

        with patch.object(voice, "sd") as audio:
            audio.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
            audio.query_devices.return_value = [
                {"name": "Speaker", "max_input_channels": 0, "hostapi": 0},
                {"name": "Headset", "max_input_channels": 1, "hostapi": 0},
            ]
            self.listener.model = Mock()
            audio.RawInputStream.side_effect = PortAudioError("private detail", -9985)
            self.listener._run()
            self.assertIn("-9985", self.window.voice_label.text())
            self.assertNotIn("private", self.window.voice_label.text())
            self.assertEqual(self.window.mic_input.count(), 2)
            self.assertIn("Headset", self.window.mic_input.itemText(1))
            self.assertTrue(self.window.mic_input.isVisible())
            self.bus.emit("voice_retry", 0)
            self.bus.emit("voice_retry", True)
            audio.RawInputStream.assert_called_once()
            audio.RawInputStream.side_effect = None
            ready = threading.Event()
            audio.sleep.side_effect = lambda ms: (ready.set(), time.sleep(.01))
            self.window.mic_input.setCurrentIndex(1)
            self.window.retry_mic.click()
            self.assertTrue(ready.wait(2))
            self.app.processEvents()
            self.assertTrue(self.window.talk_button.isEnabled())
            self.assertFalse(self.window.mic_input.isVisible())
            audio.WasapiSettings.assert_called_once_with(auto_convert=True)
            self.assertEqual(audio.RawInputStream.call_args.kwargs["device"], 1)
            self.assertEqual(audio.RawInputStream.call_count, 2)
            self.listener.stop()

    def test_change_mic_releases_active_stream_before_user_selects_another(self):
        with patch.object(voice, "sd") as audio:
            audio.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
            audio.query_devices.return_value = [{"name": "Headset", "max_input_channels": 1, "hostapi": 0}]
            self.listener.model = Mock()
            ready = threading.Event()
            audio.sleep.side_effect = lambda ms: (ready.set(), time.sleep(.01))
            self.listener.start()
            self.assertTrue(ready.wait(2))
            self.app.processEvents()
            self.assertTrue(self.window.change_mic.isVisible())
            self.window.change_mic.click()
            self.listener._thread.join(timeout=2)
            self.app.processEvents()
            self.assertFalse(self.listener._thread.is_alive())
            self.assertFalse(self.listener._audio_worker.is_alive())
            self.assertFalse(self.window.talk_button.isEnabled())
            self.assertTrue(self.window.retry_mic.isVisible())
            audio.RawInputStream.assert_called_once()
            audio.RawInputStream.return_value.__exit__.assert_called_once()
            ready.clear()
            self.window.mic_input.setCurrentIndex(1)
            self.window.retry_mic.click()
            self.assertTrue(ready.wait(2))
            self.app.processEvents()
            self.assertIn("input 0", self.window.voice_label.text())
            self.assertEqual(audio.RawInputStream.call_args.kwargs["device"], 0)
            self.listener.stop()

    def test_device_change_requires_new_selection(self):
        with patch.object(voice, "sd") as audio:
            self.listener._input_devices = {1: ("Original", "Windows WASAPI")}
            self.listener._input_device = 1
            with patch.object(voice, "_input_devices", return_value={1: ("Other", "Windows WASAPI")}):
                self.listener._run()
            audio.RawInputStream.assert_not_called()
            self.assertIn("Other", self.window.mic_input.itemText(1))

    def test_retry_mic_reopens_default_stream_once_and_never_after_shutdown(self):
        with patch.object(voice, "sd") as audio:
            self.listener.model = Mock()
            self.listener._mic_status = "device"
            self.listener._publish_state()
            self.assertTrue(self.window.retry_mic.isVisible())
            self.assertFalse(self.window.talk_button.isEnabled())
            ready = threading.Event()
            audio.sleep.side_effect = lambda ms: (ready.set(), time.sleep(.01))
            self.window.retry_mic.click()
            self.assertTrue(ready.wait(2))
            self.app.processEvents()
            self.assertTrue(self.window.talk_button.isEnabled())
            self.assertFalse(self.window.retry_mic.isVisible())
            self.bus.emit("voice_retry")
            self.listener.stop()
            self.bus.emit("voice_retry")
            audio.RawInputStream.assert_called_once()
            self.assertFalse(self.listener._running)

    def test_startup_and_manual_capture_indicator(self):
        self.assertFalse(self.window.talk_button.isEnabled())
        self.listener._mic_status = "ready"
        self.listener._publish_state()
        self.assertTrue(self.window.talk_button.isEnabled())
        self.window.talk_button.click()
        self.assertIn("Listening", self.window.voice_label.text())
        self.assertFalse(self.window.talk_button.isEnabled())
        self.bus.emit("interrupt_autonomy")
        self.assertTrue(self.window.talk_button.isEnabled())

    def test_upload_waits_for_visible_dashboard_then_clears_indicator(self):
        entered = threading.Event()
        resume = threading.Event()
        def post(*args, **kwargs):
            entered.set()
            resume.wait(2)
            return self.post.return_value
        self.post.side_effect = post
        results = []
        worker = threading.Thread(target=lambda: results.append(
            self.listener._transcribe_online(b"clip", generation=self.listener._generation)))
        worker.start()
        try:
            self.assertFalse(entered.wait(.04))
            deadline = time.monotonic() + 2
            while not entered.is_set() and time.monotonic() < deadline:
                self.app.processEvents()
                entered.wait(.005)
            self.assertTrue(entered.is_set())
            self.assertIn("Groq", self.window.voice_label.text())
            self.assertNotIn("fixture", self.window.voice_label.text())
        finally:
            resume.set()
            worker.join(2)
        self.app.processEvents()
        self.assertEqual(results, ["open calculator"])
        self.assertNotIn("upload", self.window.voice_label.text().lower())

    def test_hidden_dashboard_and_cancelled_clips_never_upload(self):
        self.window.hide()
        self.assertIsNone(self.listener._transcribe_online(b"clip", generation=0))
        self.window.show()
        self.bus.emit("interrupt_autonomy")
        self.assertIsNone(self.listener._transcribe_online(b"clip", generation=0))
        self.post.assert_not_called()

    def test_cancel_between_notice_and_upload_never_sends_audio(self):
        def cancel(state):
            if state["notice"]:
                self.bus.emit("interrupt_autonomy")
        self.bus.subscribe("voice_state", cancel)
        self.assertIsNone(self.listener._transcribe_online(b"clip", generation=0))
        self.post.assert_not_called()
        self.assertNotIn("upload", self.window.voice_label.text().lower())

    def test_unresponsive_dashboard_uses_local_transcript(self):
        self.listener.rec.AcceptWaveform.return_value = True
        self.listener.rec.Result.return_value = '{"text":"open editor"}'
        commands = []
        done = threading.Event()
        def received(payload):
            commands.append(payload)
            done.set()
        self.bus.subscribe("command_received", received)
        self.bus.emit("jarvis_wake", {"source": "app_internal"})
        self.listener._process_audio(bytes(3200))
        # Block the UI deliberately until the notice deadline expires.
        self.assertTrue(done.wait(2))
        self.assertEqual(commands, [{"text": "open editor", "source": "voice"}])
        self.post.assert_not_called()
        self.app.processEvents()
        self.assertNotIn("upload", self.window.voice_label.text().lower())
