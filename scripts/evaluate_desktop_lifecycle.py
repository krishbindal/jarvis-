"""Measure isolated dashboard launch, a read-only recall command and clean exit.

Simulates unavailable sounddevice. No microphone, external model or desktop tasks.
"""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import threading
from time import perf_counter


def child(clap, output):
    start = perf_counter()
    sys.modules["sounddevice"] = None
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    import main
    from ui.main_window import JarvisWindow

    app = QApplication([])
    timer = QTimer()
    timer.setInterval(10)
    statuses = []
    row = {"startup": "clap" if clap else "normal"}

    def step():
        window = next((w for w in app.topLevelWidgets() if isinstance(w, JarvisWindow) and w.isVisible()), None)
        if not window:
            return
        if "ready_ms" not in row:
            row["ready_ms"] = round(1000 * (perf_counter() - start), 2)
            row["voice_unavailable"] = not window.talk_button.isEnabled() and "unavailable" in window.voice_label.text()
            window._events.subscribe("command_result", lambda payload: statuses.append(payload.get("status")))
            window.command_input.setText("What did I just ask?")
            window.command_input.returnPressed.emit()
        elif statuses and "MEMORY_EMPTY" in window.execution_label.text():
            timer.stop()
            row["closed"] = window.close()

    timer.timeout.connect(step)
    timer.start()
    row["cli_exit"] = main.main(["--wait-for-clap"] if clap else [])
    row["total_ms"] = round(1000 * (perf_counter() - start), 2)
    row["statuses"] = statuses
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 9999))
        row["port_released"] = True
    row["workers"] = [t.name for t in threading.enumerate()
                      if t.name.startswith(("voice-", "tts-", "command-processor", "startup-audio"))]
    row["passed"] = (row.get("closed") is True and row.get("voice_unavailable") is True
                     and row["cli_exit"] == 0 and statuses == ["memory_empty"] and not row["workers"])
    output.write_text(json.dumps(row), encoding="utf-8")
    return int(not row["passed"])


def trial(clap):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SDL_AUDIODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1",
               PYTHON_DOTENV_DISABLED="1", GEMINI_API_KEY="", GROQ_API_KEY="", N8N_NOTIFY_TOKEN="",
               PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    for key in list(env):
        if key.startswith(("JARVIS_ALLOW_", "JARVIS_ENABLE_")):
            env[key] = "0"
    with tempfile.TemporaryDirectory() as root:
        report = Path(root) / "trial.json"
        args = [sys.executable, "-m", "scripts.evaluate_desktop_lifecycle", "--child", str(report)]
        if clap:
            args.append("--clap")
        try:
            proc = subprocess.run(args, cwd=root, env=env, timeout=25, capture_output=True)
        except subprocess.TimeoutExpired:
            return {"passed": False, "error": "timeout", "clap": clap}
        if not report.exists():
            return {"passed": False, "error": "no report", "exit": proc.returncode, "clap": clap}
        row = json.loads(report.read_text(encoding="utf-8"))
        row["process_exit"] = proc.returncode
        row["passed"] = row["passed"] and proc.returncode == 0
        return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=10)
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--clap", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        return child(args.clap, args.child)
    if not 1 <= args.cycles <= 50:
        parser.error("Choose 1 to 50 cycles.")
    rows = [trial(bool(i % 2)) for i in range(args.cycles)]
    times = sorted(r["ready_ms"] for r in rows if r["passed"])
    result = {"os": platform.system(), "python": platform.python_version(), "qt": "offscreen",
              "sounddevice": "simulated unavailable", "passed": len(times), "total": len(rows), "cases": rows}
    if times:
        result["ready_ms"] = {"mean": round(sum(times) / len(times), 2),
                              "p50": times[math.ceil(.5 * len(times)) - 1],
                              "p95": times[math.ceil(.95 * len(times)) - 1]}
    print(json.dumps(result, indent=2))
    return int(len(times) != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
