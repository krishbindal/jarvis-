"""Instagram launcher with validated usernames and truthful open results."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import webbrowser
from typing import Any, Dict
from urllib.parse import quote

from core.action_policy import ApprovalPreview, check_action

SKILL_NAME = "instagram"
SKILL_DESCRIPTION = "Launch Instagram on Windows or request a profile in the browser."
SKILL_PATTERNS = [
    r"^(?:(?:open|launch|start)\s+)?(?:instagram|insta)(?:\s+.*)?$",
]
_USERNAME = re.compile(r"[A-Za-z0-9._]{1,30}\Z")


def _parse_username(value: str) -> str | None:
    """Only native Instagram usernames; strip the user command prefix."""
    text = value.strip()
    match = re.fullmatch(
        r"(?:open\s+)?(?:instagram|insta)(?:\s+for)?(?:\s+(.+))?",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        text = (match.group(1) or "").strip()
    text = text.removeprefix("@")
    if not text:
        return ""
    if _USERNAME.fullmatch(text) is None or text in {".", ".."}:
        return None
    return text


def _chrome_path():
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = Path(os.environ.get(variable, ""))
        path = base / "Google" / "Chrome" / "Application" / "chrome.exe"
        if base.is_absolute() and path.is_file() and not path.is_symlink():
            return path.resolve(strict=True)
    return None


def execute(target: str, extra: Dict[str, Any] = None) -> Dict[str, Any]:
    if not isinstance(target, str):
        return {"success": False, "status": "invalid_request", "message": "A text target is required."}

    from executor import system_executor as system
    intent = re.sub(r"^(?:open|launch|start)\s+", "", " ".join(target.casefold().split()))
    intent = re.sub(r"^insta(?= |$)", "instagram", intent)
    desktop = intent in {"instagram", "instagram app", "instagram desktop", "instagram desktop app",
                         "instagram on desktop", "instagram on my desktop"}
    if desktop and system.IS_WINDOWS:
        result = system._open_windows_app("Instagram")
        if result["status"] == "submitted":
            result["status"] = "app_launch_requested"
        if result["status"] == "clarification_required":
            result["message"] += " To use the browser instead, say Open Instagram website."
        return result
    website = intent in {"instagram website", "instagram web", "instagram in browser", "instagram in the browser"}
    chrome = intent in {"instagram in chrome", "instagram on chrome", "instagram in google chrome"}
    username = "" if desktop or website or chrome else _parse_username(intent)
    if username is None:
        return {
            "success": False,
            "status": "invalid_username",
            "message": "Instagram usernames may contain only letters, digits, periods and underscores (up to 30 characters).",
        }

    url = "https://www.instagram.com/" + (quote(username, safe="") + "/" if username else "")
    executable = _chrome_path() if chrome and system.IS_WINDOWS else None
    if chrome and system.IS_WINDOWS and not executable:
        return {"success": False, "status": "unavailable", "message": "Chrome was not found in a standard location."}
    identity = system._file_identity(executable) if executable else None
    browser = "Chrome" if chrome else "the default browser"
    details = {"browser": url}
    if executable:
        details["application"] = str(executable)
    denied = check_action("skill:instagram", ApprovalPreview(
        f"Open {url} in {browser}", json.dumps(details, indent=2)))
    if denied is not None:
        return denied
    from core.command_control import command_cancelled, cancelled_result
    if command_cancelled():
        return cancelled_result()
    try:
        if executable:
            if system._file_identity(executable) != identity or executable.resolve(strict=True) != executable:
                return {"success": False, "status": "target_changed", "message": "Chrome changed. Try again."}
            if command_cancelled():
                return cancelled_result()
            subprocess.Popen([str(executable), url])
            accepted = True
        else:
            accepted = webbrowser.get("chrome").open(url) if chrome else webbrowser.open(url)
    except (OSError, ValueError, webbrowser.Error):
        accepted = False
    if not accepted:
        return {
            "success": False,
            "status": "open_failed",
            "message": f"Could not send Instagram to {browser}. Check your browser settings.",
        }
    return {
        "success": True,
        "status": "browser_open_requested",
        "app_used": "chrome" if chrome else None,
        "resolved_target": url,
        "message": "Browser request sent. Page loading was not verified. Check the tab.",
    }
