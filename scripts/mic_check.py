"""Local hardware checks. Never retain a recording, device name or transcript."""
from array import array
import math
import queue
import time

from scripts.windows_test_kit import confirm


def choose_input(sd):
    """Show only actual inputs and require a deliberate choice before any capture."""
    from voice.microphone import InputSelection, input_devices
    entries = input_devices(sd)
    if not entries:
        return None
    print("Inputs (the same mic can have several drivers). Try Windows WASAPI for your microphone.")
    for index, (name, host) in entries.items():
        print(f"  [{index}] {host} - {name}")
    while True:
        value = input("Enter an input number, D for system default or Q to cancel > ").strip().lower()
        if value == "d":
            return None
        if value in {"q", ""}:
            raise EOFError
        if len(value) <= 6 and value.isascii() and value.isdecimal() and int(value) in entries:
            return InputSelection(int(value), *entries[int(value)])
        print("Choose a listed input. No microphone has been opened.")


def input_label(selected):
    return "the system default input" if selected is None else f"input {selected.index} ({selected.host} - {selected.name})"


def measure_signal(sd, report, selected=None):
    """Observe five seconds of PCM levels without speech recognition or tool dispatch."""
    from voice.microphone import input_settings
    if not confirm(f"Check {input_label(selected)} for five seconds? No recording is saved."):
        report["status"] = "declined"
        return
    chunks = queue.Queue(maxsize=8)
    drops = overflows = frames = clipped = peak = energy = 0

    def collect(data, count, timing, status):
        nonlocal drops, overflows
        if status and getattr(status, "input_overflow", False):
            overflows += 1
        if count:
            try:
                chunks.put_nowait(bytes(data))
            except queue.Full:
                drops += 1

    report["status"] = "stream_unavailable"
    try:
        with sd.RawInputStream(**input_settings(sd, selected), blocksize=1280, callback=collect) as stream:
            print("Speak normally now for five seconds.", flush=True)
            deadline = time.monotonic() + 5
            while stream.active and (remaining := deadline - time.monotonic()) > 0:
                try:
                    data = chunks.get(timeout=min(0.2, remaining))
                except queue.Empty:
                    continue
                samples = array("h", data)
                if not samples:
                    continue
                frames += len(samples)
                peak = max(peak, max(samples), -min(samples))
                energy += sum(x * x for x in samples)
                clipped += sum(abs(x) >= 32767 for x in samples)
    except Exception as exc:
        from voice.voice_input import _audio_error_code
        report.update(error_type=type(exc).__name__, portaudio_code=_audio_error_code(exc))
        return

    rms = math.sqrt(energy / frames) if frames else 0
    report.update(frames=frames, queue_drops=drops, input_overflow_events=overflows,
                  peak_percent=round(100 * peak / 32768, 2),
                  rms_dbfs=round(20 * math.log10(rms / 32768), 1) if rms else None,
                  clipped_samples=clipped)
    # Five seconds at 16 kHz with 5% tolerance for endpoint buffering.
    # Drivers that duplicate or pad frames must not pass either.
    if not 76000 <= frames <= 84000 or drops or overflows:
        report["status"] = "signal_incomplete"
    elif not peak:
        report["status"] = "signal_silent"
    elif clipped / frames >= 0.01:
        report["status"] = "signal_clipping"
    elif rms < 104:  # Approximately -50 dBFS. A troubleshooting hint, not an accuracy score.
        report["status"] = "signal_low"
    else:
        report["status"] = "signal_detected"
