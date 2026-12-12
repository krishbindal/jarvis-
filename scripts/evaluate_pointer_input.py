"""Exercise pointer dispatch on a private X11 display with simulated consent."""
import json
import shutil
import subprocess
import sys
from unittest.mock import patch


def evaluate():
    import tkinter as tk

    from automation.executor import _execute_step
    from automation.plan import AutomationStep
    from core.action_policy import get_action_approvals
    from executor.desktop_input import get_desktop_input

    root = tk.Tk()
    other = tk.Toplevel(root)
    received = []
    for window, name in ((root, "original"), (other, "other")):
        window.bind("<Button-1>", lambda event, name=name: received.append([name, event.x, event.y]))
    mouse = get_desktop_input()
    cases = []
    try:
        for case, expected in [
            ("cursor_moved", "success"),
            ("window_moved", "target_changed"),
            ("window_covered", "target_changed"),
            ("denied", "approval_required"),
        ]:
            root.geometry("200x160+50+50")
            other.geometry("200x160+350+50")
            root.update()
            mouse.moveTo(110, 120)
            root.update()
            received.clear()

            def respond(action, target):
                mouse.moveTo(410, 120)
                if case == "window_moved":
                    root.geometry("200x160+70+50")
                elif case == "window_covered":
                    other.geometry("200x160+50+50")
                root.update()
                if case == "window_covered":
                    other.lift()
                    root.update()
                    if root.winfo_containing(110, 120) != other:
                        raise RuntimeError("Fixture failed to cover the destination.")
                return case != "denied"

            with patch.object(get_action_approvals(), "request", side_effect=respond) as approval:
                result = _execute_step(AutomationStep(action="click", target="Save"))
            root.update()
            expected_events = [["original", 60, 70]] if expected == "success" else []
            passed = (result["status"] == expected and received == expected_events and approval.call_count == 1)
            cases.append({"case": case, "status": result["status"], "events": list(received),
                          "approvals": approval.call_count, "passed": passed})
    finally:
        root.destroy()
    passed = sum(c["passed"] for c in cases)
    print(json.dumps({"passed": passed, "total": len(cases), "cases": cases}, indent=2))
    return int(passed != len(cases))


if __name__ == "__main__":
    runner = shutil.which("xvfb-run")
    if not runner:
        raise SystemExit("Install xvfb and xauth for the private pointer evaluation.")
    raise SystemExit(subprocess.run([
        runner, "-a", sys.executable, "-c",
        "from scripts.evaluate_pointer_input import evaluate; raise SystemExit(evaluate())",
    ]).returncode)
