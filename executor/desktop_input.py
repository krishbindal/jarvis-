"""Load the optional keyboard and mouse backend when an action needs it."""
import os
import sys


def get_desktop_input():
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        raise RuntimeError("Desktop input requires an X11 display.")
    try:
        import pyautogui
    except Exception as exc:
        raise RuntimeError(f"Desktop input unavailable: {exc}") from exc
    return pyautogui


def write_desktop_text(keyboard, text: str) -> None:
    """Dispatch text with PyAutoGUI using the supported keyboard layout."""
    if not sys.platform.startswith("linux") or "<" not in text:
        keyboard.typewrite(text, interval=0.02)
        return

    # On a US X11 map PyAutoGUI requests the less-than keycode with Shift,
    # producing greater-than. Verify the alternate chord before typing any part.
    from Xlib.display import Display
    display = Display()
    try:
        less = display.keysym_to_keycode(ord("<"))
        if less and display.keycode_to_keysym(less, 1) == ord("<"):
            keyboard.typewrite(text, interval=0.02)
            return
        comma = display.keysym_to_keycode(ord(","))
        if not comma or display.keycode_to_keysym(comma, 1) != ord("<"):
            raise ValueError("Cannot type less-than reliably on this keyboard layout.")
    finally:
        display.close()

    for index, segment in enumerate(text.split("<")):
        if index:
            keyboard.hotkey("shift", ",")
        if segment:
            keyboard.typewrite(segment, interval=0.02)
