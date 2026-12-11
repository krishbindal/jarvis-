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
        if command_cancelled():
            return "cancelled", sent
        try:
            current = focus.current()
        except Exception:
            current = None
        if current is None:
            return "focus_unavailable", sent
        if current != destination:
            return "focus_changed", sent
        if command_cancelled():
            return "cancelled", sent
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
