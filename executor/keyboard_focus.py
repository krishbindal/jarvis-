"""Observe native window identity while a keyboard operation is pending."""
from contextlib import contextmanager
from dataclasses import dataclass
import os
import sys
import time

from core.command_control import command_cancelled

SELECT_TIMEOUT = 8
REFOCUS_TIMEOUT = 5


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int = 0


class WindowsFocus:
    def current(self):
        import win32gui
        import win32process
        handle = win32gui.GetForegroundWindow()
        if handle:
            _, pid = win32process.GetWindowThreadProcessId(handle)
            if pid:
                return Window(handle, pid)
        return None

    def describe(self, window):
        from utils.system_context import get_active_process_name
        return get_active_process_name(window.handle), window.pid == os.getpid()


class X11Focus:
    def __init__(self, display):
        self.display = display

    def current(self):
        focus = self.display.get_input_focus().focus
        handle = getattr(focus, "id", 0)
        if not handle or handle == self.display.screen().root.id:
            return None
        return Window(handle)

    def describe(self, window):
        from Xlib import Xatom
        node = self.display.create_resource_object("window", window.handle)
        root = self.display.screen().root.id
        pid_atom = self.display.intern_atom("_NET_WM_PID", only_if_exists=True)
        label = ""
        own = False
        while node.id != root:
            names = node.get_wm_class()
            if names and not label:
                label = names[-1]
            if pid_atom:
                prop = node.get_property(pid_atom, Xatom.CARDINAL, 0, 1)
                if prop is not None and len(prop.value) and prop.value[0] == os.getpid():
                    own = True
            node = node.query_tree().parent
        return label or "X11 window", own


@contextmanager
def keyboard_focus():
    if sys.platform == "win32":
        yield WindowsFocus()
    elif sys.platform.startswith("linux") and os.environ.get("DISPLAY"):
        from Xlib.display import Display
        display = Display()
        try:
            yield X11Focus(display)
        finally:
            display.close()
    else:
        raise RuntimeError("Keyboard focus observation requires Windows or X11.")


def select_destination(focus):
    """If the assistant owns focus, let the user select a window before consent."""
    from core.action_policy import get_action_approvals
    window = focus.current()
    if window is None:
        return None, ""
    label, own = focus.describe(window)
    if not own:
        return window, label
    if not get_action_approvals().prompt_for_keyboard_window():
        return None, ""
    deadline = time.monotonic() + SELECT_TIMEOUT
    while not command_cancelled() and time.monotonic() < deadline:
        time.sleep(0.05)
        candidate = focus.current()
        if candidate and candidate != window:
            label, own = focus.describe(candidate)
            if not own:
                return candidate, label
    return None, ""


def wait_for_destination(focus, destination):
    """After the modal approval, wait only for the originally selected window."""
    deadline = time.monotonic() + REFOCUS_TIMEOUT
    while not command_cancelled():
        if focus.current() == destination:
            return True
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    return False
