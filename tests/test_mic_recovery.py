"""Deterministic PortAudio fixtures for input selection, signal checks and stalls."""
from array import array
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from scripts import evaluate_microphone as mic, mic_check, windows_test_kit as kit
from utils.events import EventBus
from voice import voice_input as voice
from voice.microphone import InputSelection, input_settings


def backend():
    sd = MagicMock()
    sd.query_hostapis.return_value = [{"name": "Windows WASAPI"}]
    sd.query_devices.return_value = [
        {"name": "Output only", "hostapi": 0, "max_input_channels": 0},
        {"name": "Private device", "hostapi": 0, "max_input_channels": 1},
    ]
    return sd


class HardwareChecks(unittest.TestCase):
    def setUp(self):
        self.sd = backend()
        self.selected = InputSelection(1, "Private device", "Windows WASAPI")

    def test_selection_is_explicit_output_only_rejected_and_default_separate(self):
        with patch("builtins.input", side_effect=["0", "-1", "1", "D", ""]), patch("builtins.print"):
            self.assertEqual(mic_check.choose_input(self.sd), self.selected)
            self.assertIsNone(mic_check.choose_input(self.sd))
            with self.assertRaises(EOFError):
                mic_check.choose_input(self.sd)
        self.sd.RawInputStream.assert_not_called()
        report = mic.probe(self.sd, self.selected)
        self.assertEqual(report, {"status": "input_supported", "input_index": 1, "inputs": 1})
        self.sd.WasapiSettings.assert_called_once_with(auto_convert=True)
        self.sd.check_input_settings.assert_called_once_with(
            device=1, channels=1, dtype="int16", samplerate=16000, extra_settings=self.sd.WasapiSettings.return_value)
        self.assertNotIn("device", input_settings(self.sd))

    def test_no_capture_on_decline_or_device_reassignment(self):
        report = {}
        with patch("builtins.input", return_value=""):
            mic_check.measure_signal(self.sd, report, self.selected)
        self.assertEqual(report["status"], "declined")
        self.sd.query_devices.return_value[1]["name"] = "Replacement"
        with patch("builtins.input", return_value="yes"):
            mic_check.measure_signal(self.sd, report, self.selected)
        self.assertEqual(report["status"], "stream_unavailable")
        self.assertNotIn("Private", str(report))
        self.assertNotIn("Replacement", str(report))
        self.sd.RawInputStream.assert_not_called()

    def test_signal_check_handles_silence_clipping_quiet_and_gaps(self):
        for level, blocks, expected in [(0, 62, "signal_silent"), (10, 62, "signal_low"),
                                        (1000, 62, "signal_detected"), (32767, 62, "signal_clipping"),
                                        (1000, 31, "signal_incomplete"), (1000, 70, "signal_incomplete")]:
            with self.subTest(expected):
                report = {}
                pcm = array("h", [level, -level] * 640).tobytes()
                packets = iter(range(blocks))
                class Stream:
                    @property
                    def active(inner):
                        if next(packets, None) is None:
                            return False
                        self.sd.RawInputStream.call_args.kwargs["callback"](pcm, 1280, None, None)
                        return True
                self.sd.RawInputStream.return_value.__enter__.return_value = Stream()
                with (patch.object(mic_check, "time") as clock, patch("builtins.input", return_value="yes"),
                      patch("builtins.print")):
                    clock.monotonic.return_value = 0
                    mic_check.measure_signal(self.sd, report, self.selected)
                self.assertEqual(report["status"], expected)
                self.assertEqual(report["frames"], 1280 * blocks)
                self.assertNotIn("Private", json.dumps(report))
                self.assertEqual(self.sd.RawInputStream.call_args.kwargs["device"], 1)

    def test_kit_runs_updated_checks_with_installed_model(self):
        with (tempfile.TemporaryDirectory() as folder, patch("builtins.input", side_effect=["8", "7", "0"]),
              patch.object(kit, "run", return_value=2) as run, patch("builtins.print")):
            app = Path(folder) / "old installation"
            kit.menu(app, Path(folder) / "Results")
            self.assertEqual(run.call_count, 2)
            self.assertIn("--signal", run.call_args_list[0].args)
            for call in run.call_args_list:
                self.assertEqual(call.args[0], app)
                self.assertIn("--choose-input", call.args)
                self.assertEqual(call.kwargs["source"], Path(kit.__file__).resolve().parents[1])
        self.assertIn(Path("scripts/mic_check.py"), list(kit.sources(Path(kit.__file__).resolve().parents[1])))


class StreamRecovery(unittest.TestCase):
    def setUp(self):
        self.sd = self.enterContext(patch.object(voice, "sd", backend()))
        self.bus = EventBus()
        self.states = []
        self.bus.subscribe("voice_state", self.states.append)
        with patch.object(voice, "Model", None):
            self.listener = voice.VoiceListener(self.bus)
        self.listener.model = self.listener.rec = Mock()
        self.listener._running = True
        self.addCleanup(self.listener.stop)

    def test_active_driver_without_frames_exits_and_invalidates_capture(self):
        def wait(_):
            self.bus.emit("jarvis_wake", {"source": "app_internal"})
            self.listener._audio_buffer.write(b"private audio")
        self.sd.sleep.side_effect = wait
        with patch.object(voice, "time") as clock:
            clock.time.return_value = 10
            clock.monotonic.side_effect = [0, 2.1]
            self.listener._run()
        self.assertTrue(self.states[-1]["retry"])
        self.assertIn("stopped sending", self.states[-1]["label"])
        self.assertFalse(self.listener._audio_buffer.getvalue())
        self.assertFalse(self.listener._listening_for_command)
        self.sd.RawInputStream.return_value.__exit__.assert_called_once()
        self.sd.RawInputStream.assert_called_once()

    def test_silent_frames_prove_continuity_and_change_is_disabled_while_listening(self):
        def deliver(_):
            self.listener._callback(bytes(2560), 1280, None, None)
            self.bus.emit("jarvis_wake", {"source": "app_internal"})
            self.bus.emit("voice_change_input")
            self.assertTrue(self.listener._running)
            self.bus.emit("interrupt_autonomy")
            self.assertTrue(self.states[-1]["can_change"])
            self.bus.emit("voice_change_input")
        self.sd.sleep.side_effect = deliver
        with patch.object(voice, "time") as clock:
            clock.time.return_value = 10
            clock.monotonic.side_effect = [0, 1.9]
            self.listener._run()
        self.assertEqual(self.listener._last_callback, 1.9)
        self.assertTrue(self.states[-1]["retry"])
        self.assertFalse(self.listener._running)
        self.assertFalse(self.listener._stalled)
        self.sd.RawInputStream.assert_called_once()
