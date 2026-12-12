"""Exercise real Qt typing approvals against two windows on a private X11 display."""
import json
from multiprocessing import get_context
import os
import shutil
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep


def text_windows(pipe):
    import tkinter as tk

    root = tk.Tk()
    other = tk.Toplevel(root)
    fields = [tk.Text(parent) for parent in (root, other)]
    for field in fields:
        field.pack()
    root.update()
    pipe.send("ready")
    try:
        while True:
            root.update()
            if not pipe.poll(0.005):
                continue
            command = pipe.recv()
            if command == "close":
                break
            if command == "read":
                # X11 can deliver keys while poll() waits for the read request.
                # Dispatch queued input before sampling either text widget.
                root.update()
                pipe.send([field.get("1.0", "end-1c") for field in fields])
            else:
                fields[command].focus_force()
                root.update()
                pipe.send("focused")
    finally:
        root.destroy()
        pipe.close()


def evaluate():
    from PySide6.QtWidgets import QApplication, QMessageBox
    from core.action_policy import get_action_approvals
    from executor.agent_tools import press_key, type_text
    from ui.main_window import JarvisWindow
    from utils.events import EventBus

    app = QApplication([])
    bus = EventBus()
    manager = get_action_approvals()
    manager.configure(bus)
    window = JarvisWindow(bus)

    def wait_until(condition, timeout):
        deadline = monotonic() + timeout
        while not condition():
            if monotonic() >= deadline:
                raise RuntimeError("The typing confirmation evaluation timed out.")
            app.processEvents()
            sleep(0.005)

    ctx = get_context("spawn")
    client, server = ctx.Pipe()
    target = ctx.Process(target=text_windows, args=(server,), daemon=True)
    target.start()
    server.close()

    def receive():
        wait_until(client.poll, 5)
        return client.recv()

    def focus(index):
        client.send(index)
        if receive() != "focused":
            raise RuntimeError("Could not focus the fixture window.")

    results = []
    progress = []
    bus.subscribe("command_progress", progress.append)
    try:
        if receive() != "ready":
            raise RuntimeError("The fixture windows did not start.")
        for case, button, recipient, expected in [
            ("deny", QMessageBox.StandardButton.No, 0, "approval_required"),
            ("approve_other_window", QMessageBox.StandardButton.Yes, 1, "focus_changed"),
            ("approve_original_window", QMessageBox.StandardButton.Yes, 0, "success"),
            ("select_from_assistant", QMessageBox.StandardButton.Yes, 1, "success"),
            ("shortcut_other_window", QMessageBox.StandardButton.Yes, 1, "focus_changed"),
            ("shortcut_original_window", QMessageBox.StandardButton.Yes, 0, "success"),
        ]:
            client.send("read")
            previous = receive()
            if case == "select_from_assistant":
                from Xlib import X
                from Xlib.display import Display
                window.show()
                app.processEvents()
                display = Display()
                try:
                    display.set_input_focus(int(window.winId()), X.RevertToParent, X.CurrentTime)
                    display.sync()
                finally:
                    display.close()
                progress.clear()
            else:
                focus(0)
            result = {}
            shortcut = case.startswith("shortcut_")
            action, operand = (press_key, "backspace") if shortcut else (type_text, "Maple 17")
            worker = Thread(target=lambda: result.update(action(operand)), daemon=True)
            worker.start()
            if case == "select_from_assistant":
                wait_until(lambda: any(event.get("stage") == "keyboard_target" for event in progress), 4)
                focus(recipient)
            wait_until(lambda: bool(window._approval_boxes), 4)
            box, = window._approval_boxes.values()
            shown = operand in box.text() and "Window:" in box.text()
            if case in {"approve_other_window", "shortcut_other_window"}:
                focus(recipient)
            box.button(button).click()
            app.processEvents()
            focus(recipient)
            wait_until(lambda: not worker.is_alive(), 8)
            client.send("read")
            received = receive()
            expected_values = list(previous)
            if expected == "success":
                if shortcut:
                    expected_values[recipient] = expected_values[recipient][:-1]
                else:
                    expected_values[recipient] += "Maple 17"
            passed = shown and result.get("status") == expected and received == expected_values
            results.append({"case": case, "status": result.get("status"), "received": received,
                            "destination_and_operand_displayed": shown, "passed": passed})
        print(json.dumps({"passed": sum(r["passed"] for r in results), "total": len(results),
                          "cases": results}, indent=2))
        return int(any(not r["passed"] for r in results))
    finally:
        window.close()
        manager.configure(None)
        if target.is_alive():
            client.send("close")
            target.join(2)
        if target.is_alive():
            target.terminate()
            target.join()
        client.close()


def main():
    runner = shutil.which("xvfb-run")
    if not runner:
        raise SystemExit("Install xvfb and xauth for the private display evaluation.")
    return subprocess.run([
        runner, "-a", sys.executable, "-c",
        "from scripts.evaluate_keyboard_confirmation import evaluate; raise SystemExit(evaluate())"
    ], env={**os.environ, "QT_QPA_PLATFORM": "xcb"}).returncode


if __name__ == "__main__":
    raise SystemExit(main())
