"""Local health metrics and individually approved cleanup of stale downloads."""
from __future__ import annotations

from pathlib import Path
import re
import stat
import time

import psutil

import config
from core.action_policy import check_action
from core.command_control import cancelled_result, command_cancelled
from executor.system_executor import _mutation_path, delete_file

from core.skill_policy import skill_entry

SKILL_NAME = "system_mechanic"
SKILL_DESCRIPTION = "Inspect health or review stale JARVIS download fragments"
_CLEANUP = r"(?:(?:perform|run|do) (?:system )?cleanup|clear (?:temp|temporary) files)"
_RECOVERY = r"fix (?:unresponsive|hanging) (?:apps?|windows?)"
_HEALTH = "system health summary"
SKILL_PATTERNS = [rf"^{pattern}[.!?]?$" for pattern in (_CLEANUP, _RECOVERY, _HEALTH)]
# Match the file downloader's tempfile.mkstemp format, never a directory.
_FRAGMENT = re.compile(r"\.jarvis-[a-z0-9_]{8}\.part")
_MIN_AGE_SECONDS = 24 * 60 * 60
_MAX_FILES = 10


class SystemMechanic:
    def perform_cleanup(self) -> dict:
        """Offer stale fragments one by one through the guarded file executor."""
        cleared = 0
        try:
            root = _mutation_path(config.DOWNLOAD_DIR)
            if not root.is_dir():
                return {"success": False, "status": "unavailable", "message": "Download folder unavailable."}
            cutoff = time.time() - _MIN_AGE_SECONDS
            for path in root.iterdir():
                if command_cancelled():
                    return _stopped(cleared, cancelled_result())
                if not _FRAGMENT.fullmatch(path.name):
                    continue
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mtime > cutoff
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    continue
                result = delete_file(str(path))
                if result.get("success") is not True:
                    return _stopped(cleared, result)
                cleared += 1
                if cleared >= _MAX_FILES:
                    break
        except (OSError, RuntimeError, ValueError):
            return _stopped(cleared, {"status": "unavailable", "message": "Cannot inspect this download folder."})
        return {"success": True, "status": "file_cleanup" if cleared else "nothing_to_clean",
                "message": f"Removed {cleared} stale JARVIS download fragments. Limit per request is {_MAX_FILES}.",
                "files_cleared": cleared}

    def check_health_summary(self) -> str:
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory().percent
        disk = psutil.disk_usage(Path.home().anchor).percent
        return f"CPU usage is {cpu} percent, memory {mem} percent and home drive usage {disk} percent."


def _stopped(cleared, failure):
    return {"success": False, "status": failure["status"], "files_cleared": cleared,
            "message": f"Cleanup stopped after {cleared} removals. {failure['message']}"}


@skill_entry(SKILL_NAME)
def execute(target: str, extra: dict | None = None) -> dict:
    """A hidden action or PID can never select a different maintenance task."""
    if not isinstance(target, str) or (extra is not None and extra != {}):
        return {"success": False, "status": "invalid_request",
                "message": "Use a plain maintenance command. To close an app, request Close followed by its name."}
    request = target.strip().lower().rstrip(".!?")
    mechanic = SystemMechanic()
    if re.fullmatch(_CLEANUP, request):
        return mechanic.perform_cleanup()
    if re.fullmatch(_RECOVERY, request):
        return {"success": False, "status": "clarification_required",
                "message": "Save your work. Request Close followed by the application name to review a close request."}
    if request != _HEALTH:
        return {"success": False, "status": "invalid_request", "message": "Unrecognized maintenance request."}
    denied = check_action("skill:system_mechanic", _HEALTH)
    if denied is not None:
        return denied
    try:
        summary = mechanic.check_health_summary()
    except (OSError, psutil.Error):
        return {"success": False, "status": "unavailable", "message": "System metrics unavailable."}
    return {"success": True, "status": "success", "message": summary, "output": summary}
