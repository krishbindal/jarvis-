"""Play a fixed test sentence through the configured JARVIS speech path."""
from pathlib import Path
import sys
import time
from threading import Event


def main():
    # Support both python -m scripts.diagnose_voice and running the file directly.
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from utils.events import EventBus
    from voice.tts_engine import TTSEngine

    bus = EventBus()
    played = Event()
    def observe(payload):
        if payload.get("state") == "speaking":
            played.set()

    bus.subscribe("overlay_state", observe)
    engine = TTSEngine(bus)
    try:
        engine.speak("Jarvis speech output test.")
        deadline = time.monotonic() + 45
        while engine.is_speaking and time.monotonic() < deadline:
            time.sleep(0.02)
        if not engine.is_speaking and played.is_set():
            print("The mixer played the test sentence. Listen on the selected output device to verify audibility.")
            return 0
        print("Speech playback did not complete. Check the output device and configured speech provider.")
        return 1
    finally:
        engine.close()


if __name__ == "__main__":
    raise SystemExit(main())
