"""Voice cancellation across the audio worker, cloud worker and UI."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from utils.events import EventBus
from voice import voice_input as voice


class VoiceCancellationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(voice.config, "ALLOW_CLOUD_STT", True))
        self.enterContext(patch.object(voice.config, "GROQ_API_KEY", "fixture"))
        self.bus = EventBus()
        with patch.object(voice, "Model", None):
            self.listener = voice.VoiceListener(self.bus)
        self.listener._oww_model = None
        self.listener.rec = Mock()
        self.listener.rec.AcceptWaveform.return_value = True
        self.upload = self.enterContext(patch.object(self.listener, "_transcribe_online", return_value="open browser"))
        self.commands = []
        self.completed = []
        self.interrupts = []
        self.bus.subscribe("command_received", self.commands.append)
        self.bus.subscribe("interrupt_tts", lambda: self.interrupts.append(True))
        self.bus.subscribe("command_complete", lambda: self.completed.append(True))

    def wake(self):
        self.listener._last_wake_time = 0
        self.bus.emit("jarvis_wake", {"source": "app_internal"})

    def speak(self, phrase):
        self.wake()
        result = {"text": phrase} if isinstance(phrase, str) else phrase
        self.listener.rec.Result.return_value = json.dumps(result)
        self.listener._process_audio(bytes(1024))

    def test_silent_dashboard_updates_do_not_discard_immediate_speech(self):
        for state in ("thinking", "acting", "idle", "listening"):
            self.bus.emit("overlay_state", {"state": state})
            self.speak("stop")
        self.assertEqual(len(self.commands), 4)
        self.upload.assert_not_called()

    def test_speech_end_still_suppresses_echo_without_extending_on_ui_updates(self):
        with patch.object(voice.time, "time", return_value=100.0) as now:
            self.bus.emit("overlay_state", {"state": "speaking"})
            now.return_value = 103.0
            self.bus.emit("overlay_state", {"state": "idle"})
            self.wake()
            self.listener.rec.Result.return_value = json.dumps({"text": "stop"})
            now.return_value = 103.2
            self.bus.emit("overlay_state", {"state": "thinking"})
            self.listener._process_audio(bytes(1024))
            self.listener.rec.AcceptWaveform.assert_not_called()
            now.return_value = 103.31
            self.listener._process_audio(bytes(1024))
        self.assertEqual(self.commands, [{"text": "stop", "source": "voice"}])

    def test_control_words_bypass_upload_and_worker_even_with_cloud_enabled(self):
        with patch.object(voice.threading, "Thread") as worker:
            for phrase in ("Stop!", "cancel.", "abort", "quiet", "please stop", "stop everything", "kill task"):
                self.speak(phrase)
            worker.assert_not_called()
        self.upload.assert_not_called()
        self.assertEqual(len(self.completed), 7)
        self.assertEqual(len(self.interrupts), 7)
        self.assertEqual([c["text"] for c in self.commands],
                         ["stop", "cancel", "abort", "stop", "stop everything", "kill task"])

    def test_recognized_local_memory_and_weather_skip_audio_upload(self):
        phrases = ("remember project is atlas", "list memories", "recall memory project",
                   "weather in london", "what is my name", "ai status",
                   "show source one", "check claim solar output rose", "clear research")
        with patch.object(voice.threading, "Thread") as worker:
            for phrase in phrases:
                self.speak(phrase)
            worker.assert_not_called()
        self.upload.assert_not_called()
        self.assertEqual([c["text"] for c in self.commands], list(phrases))

    def test_close_single_word_stop_bypasses_cloud_and_interrupts_once(self):
        self.speak({"alternatives": [{"text": "stock", "confidence": 101},
                                    {"text": "stop", "confidence": 99}]})
        self.upload.assert_not_called()
        self.assertEqual(self.commands, [{"text": "stop", "source": "voice"}])
        self.assertEqual(self.interrupts, [True])

    def test_wider_stop_margin_does_not_rewrite_actions_replies_or_weak_matches(self):
        for best, alternate, gap, answering in (
            ("stock", "stop", 2.01, False), ("stock", "stop", 2, True),
            ("stock", "cancel", 2, False), ("stock", "open calculator", 1, False),
            ("stop music", "stop", 2, False), ("stock here", "stop", 2, False),
            ("stock", "stop everything", 2, False), ("stock", "stop", -1, False),
        ):
            with self.subTest(best=best, alternate=alternate, gap=gap, answering=answering):
                result = {"alternatives": [{"text": best, "confidence": 9},
                                           {"text": alternate, "confidence": 9 - gap}]}
                self.assertEqual(voice._offline_result(result, answering=answering), best)

    def test_late_provider_ignored_after_wake_stop_shutdown_or_new_local_control(self):
        for event in ("new wake", "interrupt_autonomy", "cancel", "system_shutdown"):
            with self.subTest(event=event):
                started, resume = threading.Event(), threading.Event()
                workers = []

                def delayed(_, **kwargs):
                    workers.append(threading.current_thread())
                    started.set()
                    resume.wait(3)
                    return "open browser"

                self.upload.side_effect = delayed
                self.speak("open calculator")
                try:
                    self.assertTrue(started.wait(2))
                    if event == "new wake":
                        self.wake()
                    elif event == "cancel":
                        self.speak("cancel")
                    else:
                        self.bus.emit(event)
                finally:
                    resume.set()
                    for worker in workers:
                        worker.join(2)
                        self.assertFalse(worker.is_alive())
                expected = ["cancel"] if event == "cancel" else []
                self.assertEqual([c["text"] for c in self.commands], expected)
                self.assertEqual(len(self.completed), len(expected))
                if event == "new wake":
                    self.assertTrue(self.listener._listening_for_command)
                    self.bus.emit("interrupt_autonomy")
                self.commands.clear()
                self.completed.clear()

    def test_stop_and_shutdown_discard_capture_and_queued_utterance(self):
        self.wake()
        self.listener.rec.AcceptWaveform.return_value = False
        self.listener._process_audio(bytes(256))
        self.bus.emit("interrupt_autonomy", {"source": "ui"})
        self.assertFalse(self.listener._listening_for_command)
        self.assertEqual(self.listener._audio_buffer.getvalue(), b"")
        self.bus.emit("system_shutdown")
        self.wake()
        self.assertFalse(self.listener._listening_for_command)

    def test_busy_cloud_worker_falls_back_without_spawning_another_worker(self):
        with patch.object(voice.threading, "Thread") as worker:
            self.speak("open browser")
            self.speak("click Save")
            worker.assert_called_once()
            worker.call_args.kwargs["target"]()
        self.upload.assert_not_called()
        self.assertEqual([c["text"] for c in self.commands], ["click Save"])
        self.assertEqual(len(self.completed), 1)

    def test_provider_failure_restores_offline_text_without_private_details(self):
        self.upload.side_effect = RuntimeError("secret details")
        with patch.object(voice.threading, "Thread") as worker:
            self.speak("open calculator")
            worker.call_args.kwargs["target"]()
        self.assertEqual(self.commands, [{"text": "open calculator", "source": "voice"}])
        self.assertEqual(len(self.completed), 1)

    def test_alternatives_can_only_interrupt_and_must_be_close(self):
        with patch.object(voice.config, "ALLOW_CLOUD_STT", False):
            for text, alternative, gap in [("can sell", "cancel", .7), ("council", "cancel", 5),
                                           ("about", "open calculator", .1), ("stop music", "stop", .1)]:
                self.speak({"alternatives": [{"text": text, "confidence": 125},
                                             {"text": alternative, "confidence": 125-gap}]})
        self.assertEqual([c["text"] for c in self.commands], ["cancel", "stop music"])
        self.assertEqual(len(self.interrupts), 1)

    def test_backlog_from_cancelled_capture_cannot_enter_new_utterance(self):
        self.wake()
        self.listener._callback(b"old audio", 0, None, None)
        self.bus.emit("interrupt_autonomy")
        self.wake()
        self.listener.rec.AcceptWaveform.return_value = False
        self.listener._callback(b"new audio", 0, None, None)
        self.listener._drain_audio()
        self.listener.rec.AcceptWaveform.assert_called_once_with(b"new audio")
        self.assertEqual(self.listener._audio_buffer.getvalue(), b"new audio")

    def test_pending_explanation_cannot_consume_a_stop_alias(self):
        from core.command_router import target_reply
        for word in ("stop everything", "kill task"):
            self.assertIsNone(target_reply("explain", word))

    def test_invalid_local_transcript_does_not_trigger_an_upload(self):
        self.speak({"alternatives": [None]})
        self.upload.assert_not_called()
        self.assertEqual(self.commands, [])
        self.assertEqual(len(self.completed), 1)
        self.assertFalse(self.listener._listening_for_command)

    def test_cloud_stop_interrupts_and_worker_start_failure_uses_local_result(self):
        self.upload.return_value = "Cancel!"
        with patch.object(voice.threading, "Thread") as worker:
            worker.return_value.start.side_effect = RuntimeError("out of workers")
            self.speak("open browser")
            worker.return_value.start.side_effect = None
            self.speak("open calculator")
            worker.call_args.kwargs["target"]()
        self.assertEqual([c["text"] for c in self.commands], ["open browser", "cancel"])
        self.assertEqual(len(self.interrupts), 1)
        self.assertEqual(len(self.completed), 2)

    def test_local_notes_alternatives_are_search_terms_only(self):
        self.speak({"alternatives": [
            {"text": "search my notes for may pill", "confidence": 125},
            {"text": "search my notes for maple", "confidence": 124.8},
            {"text": "open browser", "confidence": 124.7},
            {"text": "search my notes for may", "confidence": 119},
        ]})
        self.assertEqual(self.commands, [{"text": "search my notes for may pill", "source": "voice",
                                          "voice_note_terms": ["maple"]}])
        self.upload.assert_not_called()
