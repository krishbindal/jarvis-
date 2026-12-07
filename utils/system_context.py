from typing import Dict, Any, Optional

try:
    import psutil  # type: ignore
except Exception:  # noqa: BLE001
    psutil = None

try:
    import win32gui
    import win32process
    _WIN32_AVAILABLE = True
except Exception:  # noqa: BLE001
    win32gui = None
    win32process = None
    _WIN32_AVAILABLE = False

def _foreground_handle() -> int:
    try:
        return win32gui.GetForegroundWindow() if _WIN32_AVAILABLE else 0
    except Exception:
        return 0


def get_active_window_title(hwnd: int | None = None) -> str:
    """Return the title of the current foreground window."""
    try:
        if hwnd is None:
            hwnd = _foreground_handle()
        return (win32gui.GetWindowText(hwnd) or "Unknown") if hwnd else "Unknown"
    except Exception:
        return "Unknown"

def get_system_stats() -> Dict[str, Any]:
    """Return lightweight system resource metrics."""
    try:
        if not psutil:
            return {
                "cpu_percent": 0,
                "memory_percent": 0,
                "battery_percent": None,
                "active_window": get_active_window_title()
            }
        return {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "memory_percent": psutil.virtual_memory().percent,
            "battery_percent": psutil.sensors_battery().percent if psutil.sensors_battery() else None,
            "active_window": get_active_window_title()
        }
    except Exception:
        return {
            "cpu_percent": 0,
            "memory_percent": 0,
            "battery_percent": None,
            "active_window": "System"
        }

def get_active_process_name(hwnd: int | None = None) -> str:
    """Return the name of the active process (e.g., 'chrome.exe')."""
    try:
        if not psutil or not _WIN32_AVAILABLE:
            return "Unknown"
        if hwnd is None:
            hwnd = _foreground_handle()
        if not hwnd:
            return "Unknown"
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = psutil.Process(pid)
        return process.name()
    except Exception:
        return "Unknown"


def get_foreground_observation() -> tuple[str, str]:
    """Read the title and process for the same observed foreground window."""
    hwnd = _foreground_handle()
    return get_active_window_title(hwnd), get_active_process_name(hwnd)
