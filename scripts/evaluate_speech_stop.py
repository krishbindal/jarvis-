"""Exercise the dashboard Stop button with SDL dummy audio and a local PCM fixture."""
import json
import os
from queue import Queue
from time import perf_counter
from unittest.mock import patch
import wave


def main():
    # Select an isolated audio device before importing SDL or Qt.
    os.environ["SDL_AUDIODRIVER"] = "dummy"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication, QPushButton
    import pygame
    from ui.main_window import JarvisWindow
    from utils.events import EventBus
    from voice import tts_engine

    app = QApplication([])
    bus = EventBus()
    states = Queue()
    bus.subscribe("overlay_state", states.put)
    window = JarvisWindow(bus)
    engine = tts_engine.TTSEngine(bus)
    synthesized = []

    async def render(text, path, emotion):
        synthesized.append(text)
        seconds = 5 if text == "active" else 0.1
        with wave.open(path, "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(bytes(int(seconds * 16000) * 2))

    def expect_state(expected):
        event = states.get(timeout=3)
        if event.get("state") != expected:
            raise RuntimeError(f"Expected {expected}, received {event}")

    try:
        window.show()
        app.processEvents()
        stop, = [btn for btn in window.findChildren(QPushButton) if btn.text() == "STOP"]
        with patch.object(tts_engine, "_EDGE_AVAILABLE", True), patch.object(engine, "_synthesize", render):
            engine.speak("active")
            expect_state("speaking")
            engine.speak("queued")
            channel = pygame.mixer.Channel(0)
            busy_before = channel.get_busy()
            start = perf_counter()
            stop.click()
            busy_after = channel.get_busy()
            elapsed_ms = (perf_counter() - start) * 1000
            expect_state("idle")
            engine.speak("fresh")
            expect_state("speaking")
            fresh_playing = channel.get_busy()
            expect_state("idle")
        passed = busy_before and not busy_after and fresh_playing and synthesized == ["active", "fresh"]
        print(json.dumps({
            "qt_platform": app.platformName(), "audio_driver": "SDL dummy",
            "active_clip_seconds": 5, "busy_before_stop": bool(busy_before),
            "busy_after_stop": bool(busy_after), "fresh_playing": bool(fresh_playing),
            "synthesized": synthesized, "stop_click_and_channel_check_ms": round(elapsed_ms, 3),
            "passed": bool(passed),
        }))
        return int(not passed)
    finally:
        engine.close()
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pygame.mixer.quit()


if __name__ == "__main__":
    raise SystemExit(main())
