"""Read the actual text delivered to a private Linux X11 test window."""
import json
import shutil
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep


def measure_stop(root, field):
    from core.command_control import CommandGate, command_scope
    from executor.agent_tools import type_text

    field.delete("1.0", "end")
    text = "Maple 17 " * 12
    gate = CommandGate()
    token = gate.begin()
    result = {}

    def type_in_window():
        with command_scope(token):
            result.update(type_text(text))

    worker = Thread(target=type_in_window, daemon=True)
    worker.start()
    at_stop = None
    deadline = monotonic() + 10
    try:
        while worker.is_alive() and monotonic() < deadline:
            root.update()
            length = len(field.get("1.0", "end-1c"))
            if at_stop is None and length:
                at_stop = length
                gate.interrupt()
            sleep(0.002)
    finally:
        gate.close()
        worker.join(1)
    root.update()
    actual = field.get("1.0", "end-1c")
    passed = (not worker.is_alive() and result.get("status") == "cancelled"
              and at_stop is not None and at_stop <= len(actual) < len(text)
              and actual == text[:len(actual)] and len(actual) == result.get("characters_sent"))
    return {"case": "stop_during_typing", "requested": len(text), "observed_at_stop": at_stop,
            "observed_final": len(actual), "status": result.get("status"), "passed": passed}


def evaluate():
    import tkinter as tk

    from executor.agent_tools import type_text

    root = tk.Tk()
    try:
        field = tk.Text(root)
        field.pack()
        root.update()
        field.focus_force()
        root.update()
        if root.focus_get() is not field:
            raise RuntimeError("The private test field did not receive focus.")

        cases = [
            ("embedded_command", "Maple  17 and then open Notepad", True),
            ("ascii", "".join(chr(i) for i in range(32, 127)), True),
            ("adjacent_less_than", "<<A<<", True),
            ("whitespace", "A\tB\nC  ", True),
            ("unsupported_character", "Hello é", False),
        ]
        results = []
        for name, content, supported in cases:
            field.delete("1.0", "end")
            result = type_text(content)
            root.update()
            received = field.get("1.0", "end-1c")
            expected = content if supported else ""
            passed = result["success"] is supported and received == expected
            results.append({"case": name, "expected": expected, "received": received,
                            "status": result["status"], "passed": passed})
        results.append(measure_stop(root, field))
        print(json.dumps({"passed": sum(row["passed"] for row in results), "total": len(results),
                          "cases": results}, indent=2))
        return int(any(not row["passed"] for row in results))
    finally:
        root.destroy()


def main():
    runner = shutil.which("xvfb-run")
    if not runner:
        raise SystemExit("Install xvfb and xauth to run the private X11 keyboard evaluation.")
    # Keep synthetic keystrokes isolated from the user's active desktop.
    return subprocess.run([
        runner, "-a", sys.executable, "-c",
        "from scripts.evaluate_keyboard_input import evaluate; raise SystemExit(evaluate())",
    ]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
