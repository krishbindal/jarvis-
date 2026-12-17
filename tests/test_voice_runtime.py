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
        with patch("voice.voice_input.Model", None):
            listener = VoiceListener(None)
        listener._pending_question = None
        listener._voice_reply_to = None
        listener._event_bus = MagicMock()
        listener._last_wake_time = 0.0
        listener._listening_for_command = False
        listener._silence_start_ts = 10.0
        listener._max_listen_time = 7.0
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

    def test_decoder_recycled_only_between_captures_with_same_model(self):
        listener = self._listener()
        old = listener.rec
        listener.model = object()
        with patch("voice.voice_input.KaldiRecognizer") as factory:
            for _ in range(64):
                listener._reset_recognizer()
            factory.assert_not_called()
            listener._on_jarvis_wake({"source": "app_internal"})
            factory.assert_called_once_with(listener.model, 16000)
            self.assertIs(listener.rec, factory.return_value)
            listener.rec.SetMaxAlternatives.assert_called_once_with(4)
            listener.rec.Reset.assert_called_once()
            self.assertEqual(old.Reset.call_count, 64)
            self.assertEqual(listener._captures_since_refresh, 1)

    def test_failed_refresh_keeps_previous_decoder_usable(self):
        listener = self._listener()
        old = listener.rec
        listener.model = object()
        listener._captures_since_refresh = 64
        with patch("voice.voice_input.KaldiRecognizer", side_effect=RuntimeError):
            listener._on_jarvis_wake({"source": "app_internal"})
        self.assertIs(listener.rec, old)
        old.Reset.assert_called_once()
        self.assertTrue(listener._listening_for_command)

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
                    thread.assert_not_called()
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
        self.assertEqual(listener._audio_queue.get_nowait(), (0, b"frame"))
        listener._oww_model.predict.assert_not_called()
        listener.rec.AcceptWaveform.assert_not_called()

    def test_queue_is_bounded_and_drops_overflow(self):
        listener = self._listener()
        listener._callback(b"first", 5, None, None)
        listener._callback(b"second", 6, None, None)
        self.assertEqual(listener._audio_queue.qsize(), 1)
        self.assertEqual(listener._audio_queue.get_nowait(), (0, b"first"))
        self.assertEqual(listener._dropped_frames, 1)


if __name__ == "__main__":
    unittest.main()
