"""Measure offline TALK Stop detection on TensorFlow's Mini Speech Commands ZIP."""
import argparse
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import time
import wave
import zipfile

DIGEST = "49650f2341b26d886b46b3f4fb8fed59e30300b17550f1ee4a768b3106cf93a0"
URL = "https://storage.googleapis.com/download.tensorflow.org/data/mini_speech_commands.zip"
LABELS = ("stop", "down", "go", "left", "no", "right", "up", "yes")


def sample_paths(archive, label, count):
    prefix = f"mini_speech_commands/{label}/"
    paths = [name for name in archive.namelist() if name.startswith(prefix) and name.endswith(".wav")]
    if len(paths) != 1000:
        raise ValueError(f"Expected 1000 samples for {label}")
    return sorted(paths, key=lambda name: hashlib.sha256(name.encode()).digest())[:count]


def replay(bus, listener, raw):
    with wave.open(io.BytesIO(raw), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected mono PCM16 at 16 kHz")
        frames = wav.readframes(wav.getnframes()) + bytes(48000)
    bus.emit("jarvis_wake", {"source": "app_internal"})
    for offset in range(0, len(frames), 2560):
        if not listener._listening_for_command:
            break
        listener._process_audio(frames[offset:offset + 2560])
    if listener._listening_for_command:
        bus.emit("interrupt_autonomy")


def evaluate(path, count, output):
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    import config
    from utils.events import EventBus
    from voice.voice_input import VoiceListener

    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != DIGEST:
            raise ValueError("Unexpected dataset hash")
    bus = EventBus()
    listener = VoiceListener(bus)
    if config.ALLOW_CLOUD_STT or not listener.rec:
        raise RuntimeError("Use an installed offline model without cloud STT")
    listener._oww_model = None
    commands, interrupts, completed = [], [], []
    bus.subscribe("command_received", lambda event: commands.append(event["text"]))
    bus.subscribe("interrupt_tts", lambda: interrupts.append(True))
    bus.subscribe("command_complete", lambda: completed.append(True))
    report = {
        "dataset": URL, "sha256": DIGEST, "model": Path(config.VOICE_MODEL_PATH).name,
        "python": platform.python_version(), "os": platform.system(),
        "mode": "One forced TALK activation per recorded word, 1.5 seconds of silence appended",
        "per_label": count, "labels": {},
    }
    started = time.monotonic()
    with zipfile.ZipFile(path) as archive:
        for label in LABELS:
            stats = Counter()
            for index, name in enumerate(sample_paths(archive, label, count)):
                commands.clear()
                interrupts.clear()
                completed.clear()
                replay(bus, listener, archive.read(name))
                stats["clips"] += 1
                stats["exact_stop"] += int(commands == ["stop"] and len(interrupts) == 1)
                stats["any_interrupt"] += bool(interrupts)
                stats["any_command"] += bool(commands)
                stats["missing_endpoint"] += not completed
                stats["duplicates"] += int(max(len(commands), len(interrupts), len(completed)) > 1)
                if (index + 1) % 100 == 0:
                    print(label, dict(stats), flush=True)
            report["labels"][label] = dict(stats)
            output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    listener.stop()
    report["elapsed_s"] = round(time.monotonic() - started, 2)
    report["stop_recall"] = report["labels"]["stop"]["exact_stop"] / count
    report["false_interrupt_rate"] = sum(report["labels"][word]["any_interrupt"] for word in LABELS[1:]) / (7 * count)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(report["stop_recall"], report["false_interrupt_rate"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-label", type=int, default=1000)
    args = parser.parse_args()
    if not 1 <= args.per_label <= 1000:
        parser.error("Choose 1–1000 samples per label")
    evaluate(args.archive, args.per_label, args.output)
