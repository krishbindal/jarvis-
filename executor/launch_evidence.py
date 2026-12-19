"""Observe Windows launch results without reading titles or taking screenshots."""
import ctypes
from ctypes import wintypes
import sys
import time

from core.command_control import cancelled_result, command_cancelled
from executor.keyboard_focus import WindowsFocus


def _package_id(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    read = kernel.GetApplicationUserModelId
    read.argtypes = (wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint32), wintypes.LPWSTR)
    read.restype = wintypes.LONG
    handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = ctypes.c_uint32(256)
        buffer = ctypes.create_unicode_buffer(size.value)
        return buffer.value if read(handle, ctypes.byref(size), buffer) == 0 else None
    finally:
        close(handle)


def _matching_window(package_id, executable):
    import win32gui
    focus = WindowsFocus()
    window = focus.current()
    if not window or not win32gui.IsWindowVisible(window.handle) or win32gui.IsIconic(window.handle):
        return None
    if package_id:
        matches = _package_id(window.pid) == package_id
    elif executable:
        import psutil
        matches = psutil.Process(window.pid).exe().casefold() == str(executable).casefold()
    else:
        return None
    return window if matches and focus.current() == window else None


def launch_result(name, *, package_id=None, executable=None):
    """Require two matching samples. The app might already have been open."""
    pending = {"success": True, "status": "app_launch_requested", "app_used": name.casefold(),
               "message": f"Launch requested for {name}. Check the app window."}
    if sys.platform != "win32" or not (package_id or executable):
        return pending
    previous = None
    deadline = time.monotonic() + 1.5
    for _ in range(21):
        if command_cancelled():
            break
        try:
            window = _matching_window(package_id, executable)
        except (ImportError, AttributeError):
            break
        except Exception:
            # Access denied, exited process or a disappearing HWND. Never retry the launch.
            window = None
        if command_cancelled() or time.monotonic() >= deadline:
            break
        if window and previous == window:
            return {**pending, "status": "app_window_observed",
                    "message": f"Observed a matching foreground window for {name}."}
        previous = window
        time.sleep(0.075)
    if command_cancelled():
        return {**cancelled_result(), "message": "Stopped checking the window. The launch was already requested."}
    return pending
