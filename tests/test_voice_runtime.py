"""Regression checks for audio callback isolation and wake timing."""
import io
import queue
import threading
import unittest
from unittest.mock import MagicMock, patch

from voice.voice_input import VoiceListener


class VoiceRuntimeTests(unittest.TestCase):
    def _listener(self):
        # Construct state without loading hardware, downloading models or opening a mic.
        listener = VoiceListener.__new__(VoiceListener)
        listener._pending_question = None
        listener._voice_reply_to = None
        listener._event_bus = MagicMock()
        listener._last_wake_time = 0.0
        listener._listening_for_command = False
        listener._silence_start_ts = 10.0
        listener._max_listen_time = 7.0
        listener._buffer_lock = threading.Lock()
        listener._audio_buffer = io.BytesIO(b"stale audio")
        listener._audio_queue = queue.Queue(maxsize=1)
        listener._dropped_frames = 0
        listener._oww_model = MagicMock()
        listener.ambient_mode = True
        listener._is_jarvis_speaking = False
        listener._last_speaking_ts = 0.0
        listener.rec = MagicMock()
        listener.rec.AcceptWaveform.return_value = False
        return listener

    def test_talk_resets_timeout_after_long_idle(self):
        listener = self._listener()
        with patch("voice.voice_input.time.time", return_value=200.0):
            listener._on_jarvis_wake({"source": "app_internal"})
        self.assertTrue(listener._listening_for_command)
        self.assertEqual(listener._silence_start_ts, 200.0)
        self.assertEqual(listener._audio_buffer.getvalue(), b"")

        with patch("voice.voice_input.time.time", return_value=200.25):
            listener._process_audio(b"\\x00" * 256)
        listener.rec.Result.assert_not_called()

    def test_new_wake_cannot_rebind_an_utterance_already_in_progress(self):
        listener = self._listener()
        listener._pending_question = MagicMock(side_effect=[17, 18])
        with patch("voice.voice_input.time.time", return_value=100) as clock:
            listener._on_jarvis_wake({"source": "app_internal"})
            clock.return_value = 103
            listener._on_jarvis_wake({"source": "app_internal"})
        self.assertEqual(listener._voice_reply_to, 17)
        self.assertEqual(listener._silence_start_ts, 100)
        listener._pending_question.assert_called_once()

    def test_transcript_filter_keeps_short_replies_bound_and_stop_words_distinct(self):
        from unittest.mock import call
        cases = [
            ("calculator", None, []),
            ("calculator", 7, [{"text": "calculator", "source": "voice", "voice_reply_to": 7, "voice_reply_only": True}]),
            ("stavros", 7, []),
            ("cancel.", 7, [{"text": "cancel", "source": "voice"}]),
            ("quiet", 7, []),
        ]
        for transcript, question, expected in cases:
            with self.subTest(transcript=transcript, question=question):
                listener = self._listener()
                listener._pending_question = lambda: question
                listener._on_jarvis_wake({"source": "app_internal"})
                listener.rec.AcceptWaveform.return_value = True
                listener.rec.Result.return_value = '{"text": "' + transcript + '"}'
                with (
                    patch("voice.voice_input.config.ALLOW_CLOUD_STT", False),
                    patch("voice.voice_input.threading.Thread") as thread,
                ):
                    listener._process_audio(bytes(256))
                    thread.call_args.kwargs["target"]()
                calls = listener._event_bus.emit.call_args_list
                self.assertEqual([item for item in calls if item.args[0] == "command_received"],
                                 [call("command_received", item) for item in expected])
                self.assertEqual(call("interrupt_tts") in calls, transcript in {"quiet", "cancel."})

    def test_force_flush_finalizes_the_pending_utterance(self):
        listener = self._listener()
        listener._listening_for_command = True
        listener.rec.FinalResult.return_value = '{"text": "open the calculator"}'
        delivered = threading.Event()
        listener._event_bus.emit.side_effect = lambda name, *args: (
            delivered.set() if name == "command_received" else None
        )
        with patch("voice.voice_input.config.ALLOW_CLOUD_STT", False):
            listener._process_audio(bytes(256))
            self.assertTrue(delivered.wait(2))
        listener.rec.FinalResult.assert_called_once()
        listener.rec.Result.assert_not_called()
        self.assertFalse(listener._listening_for_command)

    def test_offline_frames_are_not_retained_for_upload(self):
        listener = self._listener()
        listener._listening_for_command = True
        listener._audio_buffer = io.BytesIO()
        with (
            patch("voice.voice_input.time.time", return_value=11),
            patch("voice.voice_input.config.ALLOW_CLOUD_STT", False),
        ):
            listener._process_audio(bytes(256))
        listener.rec.AcceptWaveform.assert_called_once()
        self.assertEqual(listener._audio_buffer.getvalue(), b"")

    def test_short_empty_utterance_completes_without_cloud_transcription(self):
        listener = self._listener()
        listener._listening_for_command = True
        listener.rec.AcceptWaveform.return_value = True
        listener.rec.Result.return_value = '{"text": ""}'
        completed = threading.Event()
        listener._event_bus.emit.side_effect = lambda name, *args: (
            completed.set() if name == "command_complete" else None
        )
        with (
            patch("voice.voice_input.config.ALLOW_CLOUD_STT", True),
            patch("voice.voice_input.config.GROQ_API_KEY", "dummy"),
            patch("voice.voice_input.is_online", return_value=True),
            patch.object(listener, "_transcribe_online") as upload,
        ):
            listener._process_audio(bytes(256))
            self.assertTrue(completed.wait(2))
            upload.assert_not_called()

    def test_upload_checks_consent_at_point_of_use(self):
        listener = self._listener()
        with (
            patch("voice.voice_input.config.ALLOW_CLOUD_STT", False),
            patch("voice.voice_input.config.GROQ_API_KEY", "dummy"),
            patch("voice.voice_input.requests.post") as post,
        ):
            self.assertIsNone(listener._transcribe_online(bytes(256)))
            post.assert_not_called()

    def test_portaudio_callback_only_queues_frames(self):
        listener = self._listener()
        listener._callback(b"frame", 5, None, None)
        self.assertEqual(listener._audio_queue.get_nowait(), b"frame")
        listener._oww_model.predict.assert_not_called()
        listener.rec.AcceptWaveform.assert_not_called()

    def test_queue_is_bounded_and_drops_overflow(self):
        listener = self._listener()
        listener._callback(b"first", 5, None, None)
        listener._callback(b"second", 6, None, None)
        self.assertEqual(listener._audio_queue.qsize(), 1)
        self.assertEqual(listener._audio_queue.get_nowait(), b"first")
        self.assertEqual(listener._dropped_frames, 1)


if __name__ == "__main__":
    unittest.main()
