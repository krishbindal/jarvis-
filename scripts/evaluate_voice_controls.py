"""Exercise offline voice control events with synthetic speech, without executing tools."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from time import perf_counter

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"

import config
from scripts.evaluate_voice_wav import deliver_wav, VoiceListener
from utils.events import EventBus


# Each row expects a specific command payload (or silence) and speech interrupt count.
CASES = (
    ("stop", ["stop"], 1), ("cancel", ["cancel"], 1), ("abort", ["abort"], 1),
    ("quiet", [], 1), ("please stop", ["stop"], 1), ("quiet please", [], 1),
    ("about", [], 0), ("a boat", [], 0), ("can sell", [], 0), ("council", [], 0),
    ("stop music", ["stop music"], 0), ("cancel my order", ["cancel my order"], 0),
    ("open calculator", ["open calculator"], 0),
)


def main():
    if config.ALLOW_CLOUD_STT:
        raise SystemExit("Disable cloud STT before running this evaluation.")
    bus = EventBus()
    listener = VoiceListener(bus)
    if listener.rec is None:
        raise SystemExit("Set VOICE_MODEL_PATH to an installed Vosk model.")
    interrupts, commands, completed = [], [], []
    bus.subscribe("interrupt_tts", lambda: interrupts.append(True))
    bus.subscribe("command_received", lambda event: commands.append(event["text"]))
    bus.subscribe("command_complete", lambda: completed.append(True))
    results = []
    with tempfile.TemporaryDirectory() as folder:
        wav = Path(folder) / "phrase.wav"
        for phrase, expected, count in CASES:
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"flite=text={phrase}:voice=slt",
                "-af", "apad=pad_dur=1.5", "-ar", "16000", "-ac", "1", str(wav),
            ], check=True, timeout=20)
            interrupts.clear()
            commands.clear()
            completed.clear()
            listener._last_wake_time = 0  # Skip cooldown between independent fixtures.
            start = perf_counter()
            deliver_wav(bus, listener, wav)
            results.append({
                "phrase": phrase, "commands": list(commands), "interrupts": len(interrupts),
                "completions": len(completed), "processing_ms": round((perf_counter() - start) * 1000, 2),
                "passed": commands == expected and len(interrupts) == count and len(completed) == 1,
            })
            if listener._listening_for_command:
                bus.emit("interrupt_autonomy")
    passed = sum(result["passed"] for result in results)
    print(json.dumps({"model": Path(config.VOICE_MODEL_PATH).name, "passed": passed,
                      "total": len(results), "cases": results}, indent=2))
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
