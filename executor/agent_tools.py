from __future__ import annotations

"""Lightweight tool abstractions for the agent planner."""

import time
from typing import Dict, Any

from core.command_control import cancelled_result, command_cancelled
from executor.keyboard_focus import keyboard_focus, select_destination, wait_for_destination
from executor.desktop_input import dispatch_shortcut, get_desktop_input, shortcut_is_mapped, supports_keyboard_text, write_desktop_text

from executor.system_executor import open_app as system_open_app, capture_screen
from utils.system_context import get_active_process_name, get_active_window_title, get_foreground_observation


def open_app(name: str) -> Dict[str, Any]:
    return system_open_app(name)


def _keyboard_failure(status):
    messages = {"cancelled": "Keyboard operation stopped.",
                "focus_changed": "The selected window lost focus.",
                "focus_unavailable": "Could not identify the destination window.",
                "release_unverified": "Could not confirm release of all shortcut keys. Check the keyboard before retrying.",
                "error": "Keyboard dispatch failed. Any in-flight key event is unverified."}
    return {"success": False, "status": status, "message": messages[status]}


def _approved_keyboard_action(action, field, operand, dispatch):
    from core.action_policy import check_action

    try:
        if command_cancelled():
            return _keyboard_failure("cancelled")
        with keyboard_focus() as focus:
            destination, label = select_destination(focus)
            if command_cancelled():
                return _keyboard_failure("cancelled")
            if destination is None:
                return _keyboard_failure("focus_unavailable")
            denied = check_action(action, {"Window": f"{label} (0x{destination.handle:x})", field: operand})
            if denied is not None:
                return denied
            if not wait_for_destination(focus, destination):
                return _keyboard_failure("cancelled" if command_cancelled() else "focus_changed")
            try:
                return dispatch(get_desktop_input(), focus, destination)
            except Exception:
                return _keyboard_failure("error")
    except Exception:
        return _keyboard_failure("focus_unavailable")


def type_text(text: str) -> Dict[str, Any]:
    # Validate the complete operand before issuing even the first keyboard event.
    if not supports_keyboard_text(text):
        return {"success": False, "status": "unsupported_text",
                "message": "Keyboard typing supports printable ASCII, tabs and newlines on this backend."}

    def send(keyboard, focus, destination):
        status, sent = write_desktop_text(keyboard, text, focus, destination)
        if command_cancelled():
            status = "cancelled"
        if status == "success":
            return {"success": True, "status": status, "characters_sent": sent,
                    "message": f"Sent {sent} of {len(text)} characters to the keyboard input handler."}
        result = _keyboard_failure(status)
        result["characters_sent"] = sent
        result["message"] += f" Completed {sent} of {len(text)} character dispatches."
        return result

    result = _approved_keyboard_action("automation:type", "Text", text, send)
    return {"characters_sent": 0, **result}


def press_key(key: str) -> Dict[str, Any]:
    value = key.strip() if isinstance(key, str) else ""
    # '+' alone is a key. In a chord, 'ctrl++' means Ctrl plus the '+' key.
    if value == "+":
        keys = ["+"]
    elif value.endswith("++"):
        keys = value[:-2].split("+") + ["+"]
    else:
        keys = value.split("+")
    keys = [k.strip() for k in keys]
    if not all(keys):
        return {"success": False, "status": "invalid_shortcut", "message": "The shortcut contains an empty key."}

    # Uppercase letters in "Ctrl+A" name the key. On their own, keep their case.
    if len(keys) > 1 or len(keys[0]) > 1:
        keys = [k.lower() for k in keys]
    keys = ["ctrl" if k == "control" else k for k in keys]

    def send(keyboard, focus, destination):
        if not shortcut_is_mapped(keyboard, keys):
            return {"success": False, "status": "unsupported_key",
                    "message": "The keyboard backend does not support every key in this shortcut."}
        status = dispatch_shortcut(keyboard, keys, focus, destination)
        if status != "success":
            return _keyboard_failure(status)
        return {"success": True, "status": "success", "message": "Sent the shortcut to the keyboard input handler."}

    return _approved_keyboard_action("automation:press_key", "Shortcut", "+".join(keys), send)


def click(description: str = "") -> Dict[str, Any]:
    """Request consent for a specific window and screen point, then verify both."""
    from core.action_policy import check_action

    if command_cancelled():
        return cancelled_result()
    unavailable = {"success": False, "status": "target_unavailable",
                   "message": "Point at a visible window outside JARVIS and try again."}
    changed = {"success": False, "status": "target_changed",
               "message": "The approved click location changed. Point at the target and try again."}
    try:
        mouse = get_desktop_input()
        with keyboard_focus() as focus:
            x, y = mouse.position()
            target = focus.at_point(x, y)
            if target is None:
                return unavailable
            label, own = focus.describe(target.window)
            if own:
                return unavailable
            denied = check_action("automation:click", {
                "Screen point": f"({x}, {y})",
                "Window": f"{label} (0x{target.window.handle:x})",
            })
            if denied is not None:
                return denied
            if focus.at_point(x, y) != target:
                return changed
            if command_cancelled():
                return cancelled_result()
            # Hover can open another window. Recheck after restoring the cursor.
            mouse.moveTo(x, y)
            if mouse.position() != (x, y) or focus.at_point(x, y) != target:
                return changed
            if command_cancelled():
                return cancelled_result()
            mouse.click(x, y)
            return {"success": True, "status": "success",
                    "message": f"Sent a click at screen point ({x}, {y})."}
    except Exception:
        return {"success": False, "status": "error",
                "message": "Could not verify mouse dispatch. Check the window before retrying."}


def read_screen() -> Dict[str, Any]:
    """Capture the current screen and return path + active app hints."""
    shot = capture_screen()
    if not shot["success"]:
        return shot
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
