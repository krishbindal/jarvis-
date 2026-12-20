"""Supervised offline TALK test using the selected input, without tool dispatch."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import platform
from threading import Event

from scripts.windows_test_kit import confirm
from scripts.mic_check import choose_input, input_label, measure_signal

# Prompt, expected command, expected interruption of speech
CASES = (("stop", "stop", True), ("open calculator", "open calculator", False),
         ("cancel", "cancel", True), ("stop music", "stop music", False),
         ("quiet", None, True), ("search for weather", "search for weather", False))


def probe(sd, selected=None):
    from voice.microphone import input_settings
    if sd is None:
        return {"status": "backend_unavailable"}
    report = {"status": "input_unavailable"}
    try:
        devices = sd.query_devices()
        report["inputs"] = sum(device["max_input_channels"] > 0 for device in devices)
        if report["inputs"]:
            if selected is not None:
                report["input_index"] = selected.index
            sd.check_input_settings(**input_settings(sd, selected))
            report["status"] = "input_supported"
    except Exception as exc:
        report["error_type"] = type(exc).__name__
    return report


def score(case, commands, interrupts, completions):
    _, expected, interrupt = case
    matches = commands == ([] if expected is None else [expected])
    return {"trials": 1, "exact": int(matches and completions == 1 and interrupts == int(interrupt)),
            "no_completion": int(completions == 0), "false_interrupt": int(not interrupt and interrupts > 0),
            "missed_interrupt": int(interrupt and not interrupts),
            "duplicate": int(max(len(commands), completions, interrupts) > 1)}


def capture(report, rounds, selected=None):
    import config
    from utils.events import EventBus
    from voice.voice_input import VoiceListener

    if config.ALLOW_CLOUD_STT:
        report["status"] = "cloud_enabled"
        return
    bus = EventBus()
    listener = VoiceListener(bus)
    if listener.rec is None:
        report["status"] = "missing_model"
        return
    listener._oww_model = None
    ready, done = Event(), Event()
    commands, interrupts, completed = [], [], []

    def finish():
        completed.append(True)
        done.set()

    bus.subscribe("voice_state", lambda state: ready.set() if state["available"] else None)
    bus.subscribe("command_complete", finish)
    bus.subscribe("command_received", lambda event: commands.append(event["text"]))
    bus.subscribe("interrupt_tts", lambda: interrupts.append(True))
    totals = Counter()
    rows = report["cases"] = {phrase: Counter() for phrase, _, _ in CASES}
    report["status"] = "incomplete"
    try:
        if not confirm(f"Open {input_label(selected)} until the test ends?"):
            report["status"] = "declined"
            return
        if selected is None:
            listener.start()
        else:
            listener.start(selection=selected)
        if not ready.wait(8):
            report["status"] = "stream_unavailable"
            return
        for _ in range(rounds):
            for case in CASES:
                input(f'Microphone on. Press Enter then say "{case[0]}" after the cue. ')
                with listener._buffer_lock:
                    if listener._mic_status != "ready":
                        report["status"] = "stream_lost"
                        return
                    commands.clear()
                    interrupts.clear()
                    completed.clear()
                    done.clear()
                    bus.emit("jarvis_wake", {"source": "app_internal"})
                    if not listener._listening_for_command:
                        return
                print("Speak now", flush=True)
                done.wait(listener._max_listen_time + 2)
                # Completion and transcript delivery happen under the same lock.
                with listener._buffer_lock:
                    counts = score(case, commands, len(interrupts), len(completed))
                    rows[case[0]].update(counts)
                    totals.update(counts)
                    bus.emit("interrupt_autonomy")
                    if listener._mic_status != "ready":
                        report["status"] = "stream_lost"
                        return
        report["status"] = "measured"
    finally:
        listener.stop()
        report["totals"] = totals
        report["queue_drops"] = listener._dropped_frames
        report["input_overflow_events"] = listener._input_overflows
        report["threads_joined"] = all(not t or not t.is_alive() for t in (listener._thread, listener._audio_worker))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New JSON file. Existing files are preserved.")
    parser.add_argument("--choose-input", action="store_true", help="Pick a local input before checking it.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--signal", action="store_true", help="Check input levels without speech recognition.")
    modes.add_argument("--check-only", action="store_true", help="Check input support without opening the microphone.")
    parser.add_argument("--rounds", type=int, default=5, choices=range(1, 101), metavar="1-100")
    args = parser.parse_args()
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    from voice.voice_input import sd

    report = {"os": platform.system(), "release": platform.release(), "python": platform.python_version(),
              "check_only": args.check_only, "signal_only": args.signal}
    with args.output.open("x", encoding="utf-8") as stream:
        try:
            selected = choose_input(sd) if args.choose_input else None
            report.update(probe(sd, selected))
            if report["status"] == "input_supported" and not args.check_only:
                if args.signal:
                    measure_signal(sd, report, selected)
                else:
                    capture(report, args.rounds, selected)
        except (KeyboardInterrupt, EOFError):
            report["status"] = "interrupted"
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(report["status"])
    if args.signal:
        return 0 if report["status"] == "signal_detected" else 2
    if args.check_only:
        return 0 if report["status"] == "input_supported" else 2
    if report["status"] != "measured":
        return 2
    return int(not report["threads_joined"] or report["totals"]["exact"] != args.rounds * len(CASES)
               or report["queue_drops"] > 0 or report["input_overflow_events"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
