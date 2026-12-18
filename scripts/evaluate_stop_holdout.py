"""Evaluate Stop on additional Speech Commands v0.02 audio with disjoint speaker IDs."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import tarfile
import time
import zipfile

from scripts.evaluate_spoken_stop import DIGEST, replay

URL = "https://storage.googleapis.com/download.tensorflow.org/data/speech_commands_test_set_v0.02.tar.gz"
TEST_DIGEST = "cc2a00c1147c2254e9be3fa0f779d8c17421dc349b86366567a8edfa9acd51df"


def speaker(name):
    base, separator, _ = Path(name).name.partition("_nohash_")
    if not separator:
        raise ValueError("Unrecognized speaker identifier")
    return base.split("_")[-1]


def evaluate(mini, test, output):
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    import config
    from utils.events import EventBus
    from voice.voice_input import VoiceListener

    for path, expected in ((mini, DIGEST), (test, TEST_DIGEST)):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Unexpected dataset hash")
    with zipfile.ZipFile(mini) as archive:
        exclude = {speaker(name) for name in archive.namelist() if name.endswith(".wav")}
    bus = EventBus()
    listener = VoiceListener(bus)
    if config.ALLOW_CLOUD_STT or not listener.rec:
        raise RuntimeError("Use an installed offline model without cloud STT")
    listener._oww_model = None
    commands, interrupts, completed = [], [], []
    bus.subscribe("command_received", lambda event: commands.append(event["text"]))
    bus.subscribe("interrupt_tts", lambda: interrupts.append(True))
    bus.subscribe("command_complete", lambda: completed.append(True))
    stats = {}
    included = set()
    start = time.monotonic()
    try:
        with tarfile.open(test, "r|gz") as archive:
            for entry in archive:
                if not entry.isfile() or not entry.name.endswith(".wav"):
                    continue
                label = Path(entry.name).parent.name
                if label != "_silence_":
                    person = speaker(entry.name)
                    if person in exclude:
                        continue
                    included.add(person)
                commands.clear()
                interrupts.clear()
                completed.clear()
                replay(bus, listener, archive.extractfile(entry).read())
                row = stats.setdefault(label, Counter())
                row["clips"] += 1
                row["exact_stop"] += int(commands == ["stop"] and len(interrupts) == 1)
                row["any_interrupt"] += bool(interrupts)
                row["any_command"] += bool(commands)
                row["missing_endpoint"] += not completed
                row["duplicates"] += int(max(len(commands), len(interrupts), len(completed)) > 1)
                if row["clips"] % 100 == 0:
                    print(label, dict(row), flush=True)
    finally:
        listener.stop()
    result = {
        "dataset": URL, "sha256": TEST_DIGEST, "exclude_speakers_from_sha256": DIGEST,
        "included_speakers": len(included), "model": Path(config.VOICE_MODEL_PATH).name,
        "python": platform.python_version(), "os": platform.system(),
        "labels": stats, "elapsed_s": round(time.monotonic() - start, 2),
    }
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mini", type=Path)
    parser.add_argument("test", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    evaluate(args.mini, args.test, args.output)
