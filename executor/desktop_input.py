"""Load the optional keyboard and mouse backend when an action needs it."""
import os
import sys
import time

from core.command_control import command_cancelled


def get_desktop_input():
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        raise RuntimeError("Desktop input requires an X11 display.")
    try:
        import pyautogui
    except Exception as exc:
        raise RuntimeError(f"Desktop input unavailable: {exc}") from exc
    return pyautogui


def supports_keyboard_text(text) -> bool:
    return isinstance(text, str) and bool(text) and all(" " <= c <= "~" or c in "\n\t" for c in text)


def _use_shift_comma(text: str) -> bool:
    if not sys.platform.startswith("linux") or "<" not in text:
        return False
    # Verify the X11 chord before sending any part of the operand.
    from Xlib.display import Display
    display = Display()
    try:
        less = display.keysym_to_keycode(ord("<"))
        if less and display.keycode_to_keysym(less, 1) == ord("<"):
            return False
        comma = display.keysym_to_keycode(ord(","))
        if not comma or display.keycode_to_keysym(comma, 1) != ord("<"):
            raise ValueError("Cannot type less-than reliably on this keyboard layout.")
        return True
    finally:
        display.close()


def write_desktop_text(keyboard, text: str, focus, destination) -> tuple[str, int]:
    """Count completed characters, stopping when focus or cancellation changes."""
    use_chord = _use_shift_comma(text)
    sent = 0
    for char in text:
        status = _dispatch_status(focus, destination)
        if status != "success":
            return status, sent
        # Finish a key/chord, including modifier release, before checking Stop.
        # Keep the typing interval without adding PyAutoGUI's per-call pause.
        try:
            if char == "<" and use_chord:
                keyboard.hotkey("shift", ",", _pause=False)
            else:
                keyboard.press(char, _pause=False)
        except Exception:
            return "error", sent
        sent += 1
        time.sleep(0.02)
    return "success", sent


def _dispatch_status(focus, destination):
    if command_cancelled():
        return "cancelled"
    try:
        current = focus.current()
    except Exception:
        current = None
    if current is None:
        return "focus_unavailable"
    if current != destination:
        return "focus_changed"
    return "cancelled" if command_cancelled() else "success"


def shortcut_is_mapped(keyboard, keys) -> bool:
    # PyAutoGUI's isValidKey also accepts zero X11 keycodes and VkKeyScan
    # failure sentinels. Inspect the mapping the active backend actually uses.
    mapping = keyboard.platformModule.keyboardMapping
    for key in keys:
        code = mapping.get(key)
        if not isinstance(code, int) or code <= 0 or (code & 0xffff) == 0xffff:
            return False
    return True


def dispatch_shortcut(keyboard, keys, focus, destination):
    """Attempt release for every started key-down, including on interruption."""
    started = []
    status = "success"
    try:
        for key in keys:
            status = _dispatch_status(focus, destination)
            if status != "success":
                break
            started.append(key)
            keyboard.keyDown(key, _pause=False)
    except Exception:
        status = "error"
    finally:
        for key in reversed(started):
            try:
                keyboard.keyUp(key, _pause=False)
            except Exception:
                status = "release_unverified"
    return "cancelled" if status == "success" and command_cancelled() else status
