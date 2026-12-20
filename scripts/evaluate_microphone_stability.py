"""Supervised real input soak through the idle listener, without storing audio."""
import argparse
import json
import os
from pathlib import Path
import platform
import threading
import time

import psutil

from scripts.windows_test_kit import confirm


def evaluate(output, minutes, *, choose=False):
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    import config
    from scripts.evaluate_microphone import probe
    from scripts.mic_check import choose_input, input_label
    from utils.events import EventBus
    from voice.voice_input import VoiceListener, sd

    class MeteredListener(VoiceListener):
        frames = 0
        last_callback = None
        max_gap = 0.0

        def _callback(self, indata, frames, time_info, status):
            now = time.monotonic()
            if self.last_callback is not None:
                self.max_gap = max(self.max_gap, now - self.last_callback)
            self.last_callback = now
            self.frames += frames
            super()._callback(indata, frames, time_info, status)

    report = {"os": platform.system(), "release": platform.release(), "minutes_requested": minutes,
              "mode": "idle microphone, wake and cloud transcription disabled", "samples": [], "status": "incomplete"}
    listener = None
    with output.open("x", encoding="utf-8") as stream:
        try:
            selected = choose_input(sd) if choose else None
            report.update(probe(sd, selected))
            if report["status"] != "input_supported":
                return 2
            if config.ALLOW_CLOUD_STT:
                report["status"] = "cloud_enabled"
                return 2
            print(f"Using {input_label(selected)}. No audio files, transcription or tool execution.")
            if not confirm(f"Start a {minutes}-minute microphone test?"):
                report["status"] = "declined"
                return 2
            report["status"] = "incomplete"
            ready = threading.Event()
            bus = EventBus()
            bus.subscribe("voice_state", lambda state: ready.set() if state["available"] else None)
            listener = MeteredListener(bus)
            listener._oww_model = None
            if selected is None:
                listener.start()
            else:
                listener.start(selection=selected)
            if not ready.wait(8):
                report["status"] = "stream_unavailable"
                return 2
            process = psutil.Process()
            started = time.monotonic()
            first = listener.frames
            deadline = started + 60 * minutes
            next_sample = started
            while True:
                now = time.monotonic()
                if listener._mic_status != "ready" or not listener._audio_worker.is_alive():
                    report["status"] = "stream_lost"
                    return 1
                if now - (listener.last_callback or started) > 2:
                    report["status"] = "input_stalled"
                    return 1
                if now >= next_sample:
                    row = {"elapsed_s": round(now - started, 2), "frames": listener.frames - first,
                           "rss_mib": round(process.memory_info().rss / 1048576, 2),
                           "queue_drops": listener._dropped_frames, "overflows": listener._input_overflows}
                    report["samples"].append(row)
                    print(row, flush=True)
                    next_sample += 60
                if now >= deadline:
                    break
                time.sleep(min(0.5, deadline - now))
            report["status"] = "measured"
        except (EOFError, KeyboardInterrupt):
            report["status"] = "interrupted"
            return 2
        finally:
            if listener is not None:
                listener.stop()
                report.update(max_callback_gap_s=round(listener.max_gap, 3),
                              queue_drops=listener._dropped_frames, input_overflows=listener._input_overflows,
                              threads_joined=all(not t or not t.is_alive() for t in
                                                 (listener._thread, listener._audio_worker)))
            report["passed"] = (report["status"] == "measured" and report["threads_joined"]
                                and 0.95 <= report["samples"][-1]["frames"] / (minutes * 60 * 16000) <= 1.05
                                and not report["queue_drops"] and not report["input_overflows"]
                                and report["max_callback_gap_s"] <= 2)
            json.dump(report, stream, indent=2)
            print(report["status"], "PASS" if report["passed"] else "No pass", output)
    return int(not report["passed"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--choose-input", action="store_true", help="Pick a local input before checking it.")
    parser.add_argument("--minutes", default=30, type=int, choices=range(1, 1441), metavar="1-1440")
    args = parser.parse_args()
    raise SystemExit(evaluate(args.output, args.minutes, choose=args.choose_input))
