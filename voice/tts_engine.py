"""Interruptible speech playback with offline synthesis and optional Edge TTS."""

import asyncio
from collections import deque
from pathlib import Path
import tempfile
import os
import threading
import config
from core.privacy import redact
from utils.logger import get_logger
from voice.local_speech import synthesize_local

try:
    import edge_tts  # type: ignore
    _EDGE_AVAILABLE = True
except Exception:  # noqa: BLE001
    edge_tts = None
    _EDGE_AVAILABLE = False

try:
    import pygame  # type: ignore
except (ImportError, OSError):
    pygame = None

logger = get_logger(__name__)

# Premium voice options:
#   en-GB-RyanNeural     — British male (JARVIS classic)
#   en-US-GuyNeural      — American male (calm professional)
#   en-IN-PrabhatNeural  — Indian English male
#   en-GB-SoniaNeural    — British female (Friday style)
VOICE = "en-GB-RyanNeural"
RATE = "+5%"     # Slightly faster for responsiveness
PITCH = "+0Hz"   # Natural pitch

# ── Dynamic Emotion Presets ──────────────────────────────────
# Maps emotion tags to Edge-TTS rate/pitch overrides
EMOTION_PRESETS = {
    "normal":   {"rate": "+5%",  "pitch": "+0Hz"},
    "urgent":   {"rate": "+18%", "pitch": "+4Hz"},
    "relaxed":  {"rate": "-5%",  "pitch": "-2Hz"},
    "excited":  {"rate": "+12%", "pitch": "+3Hz"},
    "serious":  {"rate": "+0%",  "pitch": "-3Hz"},
    "whisper":  {"rate": "-8%",  "pitch": "-4Hz"},
}


class TTSEngine:
    """Queue local or opted-in cloud synthesis and play it through the mixer."""

    MAX_PENDING = 8
    SYNTHESIS_TIMEOUT = 30

    def __init__(self, event_bus=None) -> None:
        self._events = event_bus
        self._lock = threading.RLock()
        self._pending = deque(maxlen=self.MAX_PENDING)
        self._worker = None
        self._cancel = None
        self._synthesis = None
        self._channel = None
        self._closed = False
        if event_bus:
            event_bus.subscribe("interrupt_tts", self.stop)

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._cancel is not None or bool(self._pending)

    async def _synthesize(self, text: str, output_file: str, emotion: str = "normal") -> str:
        if config.ALLOW_CLOUD_TTS and _EDGE_AVAILABLE:
            try:
                preset = EMOTION_PRESETS.get(emotion, EMOTION_PRESETS["normal"])
                client = edge_tts.Communicate(redact(text), VOICE, rate=preset["rate"], pitch=preset["pitch"])
                await asyncio.wait_for(client.save(output_file), timeout=10)
                if os.path.getsize(output_file) > 0:
                    return output_file
            except Exception as exc:
                logger.warning("[TTS] Switching to local speech (%s)", type(exc).__name__)
        return await synthesize_local(text, Path(output_file).parent)

    def speak(self, text: str, emotion: str = "normal") -> None:
        """Queue speech in order. Under load, keep the newest pending messages."""
        if not text or not text.strip() or pygame is None:
            return
        with self._lock:
            if self._closed:
                return
            self._pending.append((text, emotion))
            if self._worker is None:
                self._worker = threading.Thread(target=self._drain, name="tts-playback", daemon=True)
                try:
                    self._worker.start()
                except RuntimeError:
                    self._worker = None
                    self._pending.clear()
                    logger.warning("[TTS] Could not start playback worker.")

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    self._worker = None
                    return
                text, emotion = self._pending.popleft()
                self._cancel = cancelled = threading.Event()
            try:
                if not pygame.mixer.get_init():
                    pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=2048)
                with tempfile.TemporaryDirectory(prefix="jarvis-tts-") as folder:
                    path = os.path.join(folder, "speech.mp3")
                    rendered = asyncio.run(self._render(text, path, emotion, cancelled))
                    if not cancelled.is_set():
                        self._play(rendered or path, text, cancelled)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning("[TTS] Speech unavailable (%s)", type(exc).__name__)
            finally:
                with self._lock:
                    self._cancel = None

    async def _render(self, text, path, emotion, cancelled):
        with self._lock:
            if cancelled.is_set():
                return
            self._synthesis = asyncio.current_task()
        try:
            return await asyncio.wait_for(self._synthesize(text, path, emotion), timeout=self.SYNTHESIS_TIMEOUT)
        finally:
            with self._lock:
                self._synthesis = None

    def _play(self, path, text, cancelled):
        sound = pygame.mixer.Sound(path)
        old_volume = None
        started = False
        try:
            with self._lock:
                if cancelled.is_set():
                    return
                channel = pygame.mixer.Channel(0)
                if pygame.mixer.music.get_busy():
                    old_volume = pygame.mixer.music.get_volume()
                    pygame.mixer.music.set_volume(old_volume * 0.2)
                channel.play(sound)
                self._channel = channel
                started = True
            if self._events:
                self._events.emit("overlay_state", {"state": "speaking", "text": text[:40]})
            while channel.get_busy() and not cancelled.wait(0.05):
                pass
        finally:
            with self._lock:
                self._channel = None
                if old_volume is not None:
                    pygame.mixer.music.set_volume(old_volume)
            if started and self._events:
                self._events.emit("overlay_state", {"state": "idle"})

    def stop(self, *_args) -> None:
        """Invalidate active and queued utterances while allowing new speech."""
        with self._lock:
            self._pending.clear()
            if self._cancel is None or self._cancel.is_set():
                return
            self._cancel.set()
            if self._synthesis is not None:
                self._synthesis.get_loop().call_soon_threadsafe(self._synthesis.cancel)
            if self._channel is not None:
                try:
                    self._channel.stop()
                except Exception as exc:
                    logger.warning("[TTS] Audio stop failed (%s)", type(exc).__name__)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self.stop()
            worker = self._worker
        if self._events:
            self._events.unsubscribe("interrupt_tts", self.stop)
        if worker and worker is not threading.current_thread():
            worker.join(timeout=1)


_engine = None
_engine_lock = threading.Lock()


def init_tts(event_bus=None) -> TTSEngine:
    """Bind the active speech engine to this application session."""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.close()
        _engine = TTSEngine(event_bus)
        return _engine


def speak(text: str, emotion: str = "normal") -> None:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = TTSEngine()
        engine = _engine
    engine.speak(text, emotion=emotion)
