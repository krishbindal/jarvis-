from __future__ import annotations

"""Lightweight tool abstractions for the agent planner."""

import time
from typing import Dict, Any

from core.command_control import command_cancelled
from executor.keyboard_focus import keyboard_focus, select_destination, wait_for_destination
from executor.desktop_input import get_desktop_input, write_desktop_text

from executor.system_executor import open_app as system_open_app, capture_screen
from utils.system_context import get_active_process_name, get_active_window_title, get_foreground_observation


def open_app(name: str) -> Dict[str, Any]:
    return system_open_app(name)


def type_text(text: str) -> Dict[str, Any]:
    # PyAutoGUI silently drops unmapped characters on some backends. Validate
    # the complete operand before issuing even the first keyboard event.
    if not text or any(not (" " <= char <= "~" or char in "\n\t") for char in text):
        return {"success": False, "status": "unsupported_text",
                "message": "Keyboard typing supports printable ASCII, tabs and newlines on this backend."}
    from core.action_policy import check_action

    sent = 0
    try:
        if command_cancelled():
            return _typing_result("cancelled", sent, len(text))
        with keyboard_focus() as focus:
            destination, label = select_destination(focus)
            if command_cancelled():
                return _typing_result("cancelled", sent, len(text))
            if destination is None:
                return _typing_result("focus_unavailable", sent, len(text))
            denied = check_action("automation:type", {"Window": f"{label} (0x{destination.handle:x})", "Text": text})
            if denied is not None:
                return denied
            status = "focus_changed"
            if wait_for_destination(focus, destination):
                try:
                    status, sent = write_desktop_text(get_desktop_input(), text, focus, destination)
                except Exception:
                    status = "error"
    except Exception:
        return _typing_result("focus_unavailable", sent, len(text))
    return _typing_result("cancelled" if command_cancelled() else status, sent, len(text))


def _typing_result(status: str, sent: int, total: int) -> Dict[str, Any]:
    messages = {"cancelled": "Typing stopped.", "focus_changed": "The destination window lost focus.",
                "focus_unavailable": "Could not identify the destination window.",
                "error": "Keyboard input or focus observation failed."}
    message = f"Sent {sent} of {total} characters to the keyboard input handler."
    if status == "error":
        message = f"Completed {sent} of {total} character dispatches. Any in-flight key event is unverified."
    if status != "success":
        message = f"{messages[status]} {message}"
    return {"success": status == "success", "status": status, "characters_sent": sent, "message": message}


def press_key(key: str) -> Dict[str, Any]:
    try:
        pyautogui = get_desktop_input()
        if "+" in key:
            parts = key.split("+")
            pyautogui.hotkey(*[p.strip() for p in parts if p.strip()])
        else:
            pyautogui.press(key.strip())
        return {"success": True, "status": "success", "message": f"Pressed {key}"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "status": "error", "message": str(exc)}


def click(description: str = "") -> Dict[str, Any]:
    """Simple click at current cursor position; description is for logging."""
    try:
        pyautogui = get_desktop_input()
        pyautogui.click()
        return {"success": True, "status": "success", "message": f"Clicked {description}".strip()}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "status": "error", "message": str(exc)}


def read_screen() -> Dict[str, Any]:
    """Capture the current screen and return path + active app hints."""
    shot = capture_screen()
    shot["active_window"] = get_active_window_title()
    shot["active_process"] = get_active_process_name()
    return shot


def get_active_app() -> Dict[str, Any]:
    window, process = get_foreground_observation()
    known_process = bool(process and process != "Unknown")
    if not known_process and (not window or window == "Unknown"):
        return {"success": False, "status": "unavailable",
                "message": "The foreground window and process could not be identified."}
    return {
        "success": True,
        "status": "success",
        "message": (f"The foreground process is {process}." if known_process
                    else "A foreground window was found. Its process name is unavailable."),
        "output": {
            "window": window,
            "process": process,
        },
    }


def scroll(amount: int | str = -800) -> Dict[str, Any]:
    """Scroll the screen by the requested amount."""
    try:
        distance = int(amount)
    except Exception:
        distance = -800
    try:
        pyautogui = get_desktop_input()
        pyautogui.scroll(distance)
        return {"success": True, "status": "success", "message": f"Scrolled {distance}"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "status": "error", "message": str(exc)}


# ── Python Code Interpreter (Phase 35) ───────────────────────

def execute_python(code: str) -> Dict[str, Any]:
    """Execute opted-in Python with a filtered environment; NOT a sandbox."""
    from executor.python_runner import run_python_code
    return run_python_code(code)


# ── Semantic UI Automation (Phase 35) ─────────────────────────

def get_ui_tree(depth: int = 3) -> Dict[str, Any]:
    """Read the Windows Accessibility tree of the active window."""
    try:
        import uiautomation as auto

        root = auto.GetForegroundControl()
        if not root:
            return {"success": False, "status": "error", "message": "No foreground window found."}

        def _walk(ctrl, d: int = 0) -> list:
            items = []
            if d > depth:
                return items
            try:
                name = ctrl.Name or ""
                ctrl_type = ctrl.ControlTypeName or ""
                auto_id = ctrl.AutomationId or ""
                entry = {"type": ctrl_type, "name": name}
                if auto_id:
                    entry["id"] = auto_id
                items.append(entry)
                for child in ctrl.GetChildren():
                    items.extend(_walk(child, d + 1))
            except Exception:
                pass
            return items

        tree = _walk(root)
        # Truncate to avoid massive payloads
        tree = tree[:80]
        summary = ", ".join([f"{e['type']}:{e['name'][:30]}" for e in tree[:20] if e.get('name')])

        return {
            "success": True,
            "status": "success",
            "message": f"UI tree: {summary[:200]}",
            "output": tree,
        }
    except ImportError:
        return {"success": False, "status": "error", "message": "uiautomation library not installed. Run: pip install uiautomation"}
    except Exception as exc:
        return {"success": False, "status": "error", "message": f"UI tree read failed: {exc}"}


def click_element(name: str) -> Dict[str, Any]:
    """Click a native Windows UI element by its Name or AutomationId."""
    try:
        import uiautomation as auto

        root = auto.GetForegroundControl()
        if not root:
            return {"success": False, "status": "error", "message": "No foreground window."}

        # Search by Name first, then by AutomationId
        target = root.GetFirstChildControl(auto.NameCondition(name))
        if not target:
            target = root.GetFirstChildControl(auto.AutomationIdCondition(name))

        if target:
            try:
                pattern = target.GetInvokePattern()
                if pattern:
                    pattern.Invoke()
                    return {"success": True, "status": "success", "message": f"Clicked element '{name}' via Invoke."}
            except Exception:
                pass
            # Fallback: click at center of the element
            rect = target.BoundingRectangle
            if rect:
                cx = (rect.left + rect.right) // 2
                cy = (rect.top + rect.bottom) // 2
                get_desktop_input().click(cx, cy)
                return {"success": True, "status": "success", "message": f"Clicked '{name}' at ({cx},{cy})."}
            return {"success": False, "status": "error", "message": f"Found '{name}' but could not click it."}
        return {"success": False, "status": "error", "message": f"Element '{name}' not found in the active window."}
    except ImportError:
        return {"success": False, "status": "error", "message": "uiautomation library not installed. Run: pip install uiautomation"}
    except Exception as exc:
        return {"success": False, "status": "error", "message": f"click_element failed: {exc}"}
