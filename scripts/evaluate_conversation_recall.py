"""Evaluate three offline voice recall questions after the history writer exits."""
import argparse
import json
from multiprocessing import get_context
import os
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch


REQUEST = "Close Notepad"
REPLY = "The user declined the approval dialog."
CASES = (
    ("what did i just ask", (REQUEST,)),
    ("what was your last reply", (REPLY,)),
    ("what happened to my last command", ("denied", REPLY)),
)


def seed(folder):
    os.chdir(folder)
    from memory import memory_store

    with patch.object(memory_store._EMBEDDING_SLOTS, "acquire", return_value=False):
        memory_store.save_interaction(REQUEST, [], {
            "message": REPLY, "status": "denied", "success": False,
        }, source="text")


def evaluate(folder, wavs):
    os.chdir(folder)
    from core.app import JarvisApp
    from core.context_state import ContextState
    from core.interaction_loop import InteractionLoop
    from memory.recall import recall_subject
    from scripts.evaluate_voice_wav import VoiceListener, deliver_wav
    from utils.events import EventBus

    results = []
    for (phrase, evidence), wav in zip(CASES, wavs, strict=True):
        bus = EventBus()
        commands = Queue()
        replies = []
        bus.subscribe("command_received", commands.put)
        bus.subscribe("command_result", replies.append)
        listener = VoiceListener(bus)
        if listener.rec is None:
            raise SystemExit("Set VOICE_MODEL_PATH to an installed Vosk model.")
        app = JarvisApp.__new__(JarvisApp)
        app._context = ContextState()
        app._events = bus
        app._interactions = InteractionLoop(bus)
        start = perf_counter()
        deliver_wav(bus, listener, wav)
        try:
            payload = commands.get(timeout=2)
        except Empty:
            payload = {"text": ""}
        # Only recall queries may enter the worker during this offline benchmark.
        with patch("core.interaction_loop.speak"):
            if recall_subject(payload["text"]):
                app._process_command_threaded(payload)
        result = replies[-1] if replies else {}
        passed = (
            payload.get("source") == "voice"
            and payload["text"].casefold() == phrase
            and result.get("status") == "memory_recalled"
            and all(item in result["message"] for item in evidence)
        )
        results.append({"expected": phrase, "recognized": payload["text"], "passed": passed,
                        "message": result.get("message"), "elapsed_ms": round((perf_counter() - start) * 1000, 2)})
    count = sum(row["passed"] for row in results)
    print(json.dumps({"passed": count, "total": len(results), "cases": results}, indent=2))
    raise SystemExit(int(count != len(results)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav_folder", type=Path, help="Folder with the three phrase-named WAV fixtures")
    args = parser.parse_args()
    wavs = [(args.wav_folder / (phrase + ".wav")).resolve() for phrase, _ in CASES]
    for wav in wavs:
        if not wav.is_file():
            parser.error(f"Missing fixture {wav}")
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    context = get_context("spawn")
    with TemporaryDirectory() as folder:
        for operation, arguments in [(seed, (folder,)), (evaluate, (folder, wavs))]:
            process = context.Process(target=operation, args=arguments)
            process.start()
            process.join()
            if process.exitcode != 0:
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
