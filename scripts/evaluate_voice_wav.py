"""Check offline command delivery using a WAV fixture and the installed Vosk model."""
import argparse
import json
import os
from queue import Empty, Queue
from time import perf_counter
import wave

import config
from utils.events import EventBus
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
from voice.voice_input import VoiceListener


def deliver_wav(bus, listener, path):
    with wave.open(str(path), "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Supply 16 kHz mono 16-bit PCM audio.")
        bus.emit("jarvis_wake", {"source": "app_internal"})
        while listener._listening_for_command and (frame := audio.readframes(1280)):
            listener._process_audio(frame)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav")
    parser.add_argument("expected", help="Expected command text")
    args = parser.parse_args()
    if not args.expected.strip():
        parser.error("Expected command text must contain a word.")
    if config.ALLOW_CLOUD_STT:
        parser.error("Set JARVIS_ALLOW_CLOUD_STT=0 for this offline evaluation.")
    bus = EventBus()
    commands = Queue()
    bus.subscribe("command_received", commands.put)
    listener = VoiceListener(bus)
    if listener.rec is None:
        parser.error("Set VOICE_MODEL_PATH to an installed Vosk model.")
    start = perf_counter()
    try:
        deliver_wav(bus, listener, args.wav)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        actual = commands.get(timeout=2)["text"]
    except Empty:
        actual = ""
    passed = actual.casefold() == args.expected.strip().casefold()
    print(json.dumps({"expected": args.expected, "recognized": actual, "passed": passed,
                      "processing_ms": round((perf_counter() - start) * 1000, 2)}))
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
