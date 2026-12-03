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
