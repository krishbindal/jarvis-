"""Speech interruption fixtures with no external synthesis or sound device."""
import asyncio
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from core.interaction_loop import InteractionLoop
from utils.events import EventBus
from voice import tts_engine as tts


class SpeechLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        self.pygame = self.enterContext(patch.object(tts, "pygame", MagicMock()))
        self.enterContext(patch.object(tts, "_EDGE_AVAILABLE", True))
        self.mixer = self.pygame.mixer
        self.channel = self.mixer.Channel.return_value
        self.channel.get_busy.return_value = False
        self.mixer.music.get_busy.return_value = False
        self.engine = tts.TTSEngine(self.bus)
        self.addCleanup(self.engine.close)

    def test_ui_stop_during_synthesis_discards_queue_and_allows_fresh_speech(self):
        entered, interrupted, finished = Event(), Event(), Event()
        requests = []
        paths = []
        states = []
        def overlay(payload):
            states.append(payload["state"])
            if payload["state"] == "idle":
                finished.set()
        self.bus.subscribe("overlay_state", overlay)

        async def render(text, path, emotion):
            paths.append(Path(path))
            paths[-1].write_bytes(b"fixture")
            requests.append(text)
            if text == "active":
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    interrupted.set()

        with patch.object(self.engine, "_synthesize", render):
            self.engine.speak("active")
            self.assertTrue(entered.wait(2))
            self.engine.speak("obsolete")
            self.bus.emit("interrupt_tts", {"source": "ui"})
            self.assertTrue(interrupted.wait(2))
            self.engine.speak("fresh")
            self.assertTrue(finished.wait(2))
            self.engine.close()
        self.assertEqual(requests, ["active", "fresh"])
        self.assertEqual(states, ["speaking", "idle"])
        self.assertEqual(self.channel.play.call_count, 1)
        self.assertFalse(any(path.exists() for path in paths))

    def test_synthesis_completing_after_stop_never_reaches_mixer(self):
        entered, release = Event(), Event()
        async def delayed(*args):
            entered.set()
            release.wait(2)  # Fixture emulates transport that cannot be interrupted.
        with patch.object(self.engine, "_synthesize", delayed):
            self.engine.speak("stale")
            self.assertTrue(entered.wait(2))
            self.bus.emit("interrupt_tts")
            release.set()
            self.engine.close()
        self.mixer.Sound.assert_not_called()
        self.channel.play.assert_not_called()

    def test_burst_uses_one_worker_and_only_keeps_latest_pending_messages(self):
        entered, release = Event(), Event()
        requests = []
        done = Event()
        async def render(text, path, emotion):
            requests.append(text)
            if text == "first":
                entered.set()
                while not release.is_set():
                    await asyncio.sleep(0.005)
        def on_state(payload):
            if payload["state"] == "idle" and requests[-1] == "11":
                done.set()
        self.bus.subscribe("overlay_state", on_state)
        with patch.object(self.engine, "_synthesize", render):
            self.engine.speak("first")
            self.assertTrue(entered.wait(2))
            worker = self.engine._worker
            for i in range(12):
                self.engine.speak(str(i))
                self.assertIs(self.engine._worker, worker)
            release.set()
            self.assertTrue(done.wait(2))
        self.assertEqual(requests, ["first"] + [str(i) for i in range(4, 12)])

    def test_close_stops_channel_restores_volume_and_detaches_listener(self):
        playing = Event()
        self.mixer.music.get_busy.return_value = True
        self.mixer.music.get_volume.return_value = 0.75
        self.channel.play.side_effect = lambda _: playing.set()
        self.channel.get_busy.return_value = True
        with patch.object(self.engine, "_synthesize", new_callable=AsyncMock) as synth:
            self.engine.speak("active")
            self.assertTrue(playing.wait(2))
            self.engine.speak("queued")
            self.engine.close()
            self.engine.speak("after shutdown")
            self.assertFalse(self.engine.is_speaking)
            synth.assert_awaited_once()
        self.channel.stop.assert_called_once()
        self.assertEqual(self.mixer.music.set_volume.call_args.args, (0.75,))
        self.assertFalse(self.bus._handlers.get("interrupt_tts"))

    def test_unavailable_mixer_or_provider_does_not_send_text(self):
        self.mixer.get_init.return_value = None
        self.mixer.init.side_effect = OSError("no device")
        with patch.object(self.engine, "_synthesize", new_callable=AsyncMock) as send:
            self.engine.speak("no mixer")
            self.engine.close()
            with patch.object(tts, "_EDGE_AVAILABLE", False):
                other = tts.TTSEngine()
                other.speak("no provider")
                self.assertFalse(other.is_speaking)
            send.assert_not_awaited()
        self.channel.play.assert_not_called()

    def test_old_ack_cannot_return_after_stop_and_another_command_reset(self):
        loop = InteractionLoop(self.bus)
        with patch("core.interaction_loop.threading.Thread") as worker, patch("core.interaction_loop.speak") as speak:
            loop.immediate_ack("first")
            delayed = worker.call_args.kwargs["target"]
            loop.stop()
            loop.reset()
            delayed()
            speak.assert_not_called()
