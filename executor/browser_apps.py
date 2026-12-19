"""Resolve named Windows browsers at known install locations without PATH or shell lookup."""
import os
from pathlib import Path


_LOCATIONS = {
    "chrome": "Google/Chrome/Application/chrome.exe",
    "msedge": "Microsoft/Edge/Application/msedge.exe",
    "firefox": "Mozilla Firefox/firefox.exe",
    "brave": "BraveSoftware/Brave-Browser/Application/brave.exe",
    "opera": "Opera/launcher.exe",
}


def windows_browser_path(browser):
    relative = _LOCATIONS.get(browser)
    if not relative:
        return None
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        root = Path(os.environ.get(key, ""))
        if not root.is_absolute() or root.as_posix().startswith("//") or ".." in root.parts:
            continue
        if key == "LOCALAPPDATA" and browser == "opera":
            root = root / "Programs"
        path = root / relative
        if path.is_file() and not path.is_symlink() and path.resolve(strict=True) == path:
            return path
    return None
