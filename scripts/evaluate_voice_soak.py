"""Paced PCM replay through a single offline listener, queue and audio worker."""
import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile
import threading
import time
import wave

import psutil

PHRASES = ("stop", "open calculator", "cancel", "stop music")
FRAME = 1280  # 80 ms of 16 kHz mono, signed 16-bit PCM
PERIOD = 4


def fixtures():
    samples = {}
    with tempfile.TemporaryDirectory() as directory:
        wav = Path(directory) / "trial.wav"
        for phrase in PHRASES:
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"flite=text={phrase}:voice=slt",
                "-ar", "16000", "-ac", "1", str(wav),
            ], check=True, timeout=20)
            with wave.open(str(wav), "rb") as audio:
                raw = audio.readframes(audio.getnframes())
            if len(raw) > 32000 * (PERIOD - 1.5):
                raise ValueError("Fixture too long for the replay interval")
            samples[phrase] = raw.ljust(32000 * PERIOD, b"\0")
    return samples


def evaluate(minutes, output):
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    import config
    from utils.events import EventBus
    from voice.voice_input import VoiceListener

    if config.ALLOW_CLOUD_STT:
        raise RuntimeError("Cloud transcription must be disabled")
    audio = fixtures()
    bus = EventBus()
    listener = VoiceListener(bus)
    if listener.rec is None:
        raise RuntimeError("Configure VOICE_MODEL_PATH")
    # Isolate TALK recognition from ambient activation and system actions.
    listener._oww_model = None
    commands, completions, interrupts = [], [], []
    bus.subscribe("command_received", lambda event: commands.append(event["text"]))
    bus.subscribe("command_complete", lambda: completions.append(time.monotonic()))
    bus.subscribe("interrupt_tts", lambda: interrupts.append(True))
    process = psutil.Process()
    listener._running = True
    worker = listener._audio_worker = threading.Thread(target=listener._drain_audio, daemon=True)
    worker.start()
    started = time.monotonic()
    rows, delays, failures = [], [], []
    frames = high_water = 0

    def sample():
        rows.append({"elapsed_s": round(time.monotonic() - started, 2),
                     "rss_mib": round(process.memory_info().rss / 1048576, 2),
                     "threads": process.num_threads(), "dropped_frames": listener._dropped_frames,
                     "completed": len(delays), "failed": len(failures)})
        print(json.dumps(rows[-1]), flush=True)

    sample()
    trials = 60 * minutes // PERIOD
    try:
        for i in range(trials):
            phrase = PHRASES[i % len(PHRASES)]
            commands.clear()
            completions.clear()
            interrupts.clear()
            bus.emit("jarvis_wake", {"source": "app_internal"})
            wake = time.monotonic()
            for offset in range(0, len(audio[phrase]), FRAME * 2):
                listener._callback(audio[phrase][offset:offset + FRAME * 2], FRAME, None, None)
                frames += 1
                high_water = max(high_water, listener._audio_queue.qsize())
                time.sleep(max(0, started + frames * FRAME / 16000 - time.monotonic()))
            if not worker.is_alive():
                raise RuntimeError("Audio worker exited prematurely")
            if len(completions) == 1:
                delays.append((completions[0] - wake) * 1000)
            if (commands != [phrase] or len(completions) != 1
                    or len(interrupts) != int(phrase in {"stop", "cancel"})):
                failures.append({"trial": i + 1, "expected": phrase, "commands": commands.copy(),
                                 "interrupts": len(interrupts), "completions": len(completions)})
                bus.emit("interrupt_autonomy")
            if (i + 1) * PERIOD % 60 == 0:
                sample()
    finally:
        listener.stop()
    passed = not failures and not listener._dropped_frames and not worker.is_alive()
    report = {
        "os": platform.system(), "python": platform.python_version(),
        "model": Path(config.VOICE_MODEL_PATH).name, "input": "Flite slt synthetic 16 kHz PCM, TALK activations",
        "minutes_requested": minutes, "duration_s": round(time.monotonic() - started, 2),
        "trials": trials, "exact_trials": trials - len(failures), "frames": frames,
        "queue_high_water": high_water, "queue_capacity": listener._audio_queue.maxsize,
        "dropped_frames": listener._dropped_frames, "worker_joined": not worker.is_alive(),
        "median_activation_to_completion_ms": round(statistics.median(delays), 2) if delays else None,
        "samples": rows, "failures": failures, "passed": passed,
    }
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return int(not passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--minutes", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.minutes <= 1440:
        parser.error("Choose 1 to 1440 minutes")
    raise SystemExit(evaluate(args.minutes, args.output))
