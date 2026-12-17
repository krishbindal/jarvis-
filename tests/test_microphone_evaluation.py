"""Test unavailable input, privacy, endpoint and interruption accounting."""
import threading
import unittest
from unittest.mock import Mock, patch

from scripts import evaluate_microphone as mic
from voice import voice_input


class MicrophoneTests(unittest.TestCase):
    def test_no_device_or_unsupported_format_is_not_a_measurement(self):
        self.assertEqual(mic.probe(None)["status"], "backend_unavailable")
        sd = Mock()
        sd.query_devices.return_value = [{"max_input_channels": 0}]
        self.assertEqual(mic.probe(sd), {"status": "input_unavailable", "inputs": 0})
        sd.check_input_settings.assert_not_called()
        sd.query_devices.return_value.append({"max_input_channels": 1})
        sd.check_input_settings.side_effect = ValueError("private device name")
        report = mic.probe(sd)
        self.assertEqual(report["status"], "input_unavailable")
        self.assertNotIn("private", str(report))
        sd.RawInputStream.assert_not_called()

    def test_only_exact_single_completion_counts(self):
        for case in mic.CASES:
            expected = [case[1]] if case[1] else []
            self.assertEqual(mic.score(case, expected, int(case[2]), 1)["exact"], 1)
            self.assertEqual(mic.score(case, expected, int(case[2]), 0)["exact"], 0)
            self.assertEqual(mic.score(case, expected, int(case[2]), 2)["duplicate"], 1)
        result = mic.score(mic.CASES[1], ["private utterance"], 1, 1)
        self.assertEqual(result["false_interrupt"], 1)
        self.assertNotIn("private", str(result))

    def test_decline_does_not_start_capture(self):
        report = {}
        with (patch.object(voice_input.config, "ALLOW_CLOUD_STT", False),
              patch.object(voice_input, "VoiceListener") as factory,
              patch("builtins.input", return_value="no")):
            mic.capture(report, 1)
        factory.return_value.start.assert_not_called()
        self.assertEqual(report["status"], "declined")

    def test_device_overflow_is_distinct_from_worker_backlog(self):
        with patch.object(voice_input, "Model", None):
            listener = voice_input.VoiceListener(None)
        listener._callback(b"x", 1, None, Mock(input_overflow=True))
        self.assertEqual(listener._input_overflows, 1)
        self.assertEqual(listener._dropped_frames, 0)

    def test_capture_counts_all_cases_and_closes_the_stream_without_tool_dispatch(self):
        report = {}
        instances = []

        def simulated(bus):
            cases = iter(mic.CASES)
            fake = Mock(_mic_status="ready", _listening_for_command=True, _max_listen_time=1,
                        _dropped_frames=0, _input_overflows=0, _thread=None, _audio_worker=None)
            fake._buffer_lock = threading.RLock()
            fake.start.side_effect = lambda: bus.emit("voice_state", {"available": True})

            def reply(_):
                _, command, interrupt = next(cases)
                bus.emit("command_complete")
                if interrupt:
                    bus.emit("interrupt_tts")
                if command:
                    bus.emit("command_received", {"text": command})

            bus.subscribe("jarvis_wake", reply)
            instances.append(fake)
            return fake

        with (patch.object(voice_input.config, "ALLOW_CLOUD_STT", False),
              patch.object(voice_input, "VoiceListener", side_effect=simulated),
              patch("builtins.input", return_value="YES"), patch("builtins.print")):
            mic.capture(report, 1)
        self.assertEqual(report["status"], "measured")
        self.assertEqual(report["totals"]["exact"], len(mic.CASES))
        instances[0].stop.assert_called_once()
