"""Conservative checks for untrusted AI-proposed open targets."""
from __future__ import annotations

import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from core.action_policy import check_action

_DANGEROUS_SCHEMES = (
    "javascript:", "data:", "vbscript:", "shell:", "ms-settings:",
    "powershell:", "command:", "ms-excel:", "ms-word:",
)
_EXECUTABLE_SUFFIXES = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse",
    ".msi", ".scr", ".com", ".lnk", ".hta", ".py", ".pyw", ".sh",
    ".desktop", ".app", ".command", ".url", ".reg", ".wsf", ".msc",
})


def inspect_open_target(target: object, resolved_type: object) -> tuple[bool, bool, str]:
    """(allowed, requires_confirmation, reason) for OS/browser opening."""
    if not isinstance(target, str) or not target.strip() or len(target) > 2048:
        return False, False, "Open target must be nonempty text under 2049 characters."
    if any(ord(char) < 32 or ord(char) == 127 for char in target):
        return False, False, "Open target contains control characters."
    value = target.strip()
    low = value.lower()
    if low.startswith(_DANGEROUS_SCHEMES):
        return False, False, "Potentially executable URI schemes are not supported."

    kind = resolved_type if isinstance(resolved_type, str) else ""
    if kind == "url":
        try:
            parsed = urlsplit(value)
            host = parsed.hostname
            # Accessing port validates its syntax and range.
            port = parsed.port
        except ValueError:
            return False, False, "Invalid URL authority or port."
        if (parsed.scheme not in ("https", "http") or not host or port == 0
                or any(char.isspace() for char in parsed.netloc) or "\\" in parsed.netloc):
            return False, False, "Only explicit http:// and https:// URLs are supported."
        if parsed.username is not None or parsed.password is not None:
            return False, False, "URLs embedding credentials are not permitted."
        return True, False, ""

    if kind != "file":
        return False, False, "Unknown open target type."
    local = value.replace("\\", "/")
    if local.startswith("//") or ":" in re.sub(r"^[a-zA-Z]:/", "", local):
        return False, False, "Use a local file path without network prefixes or alternate streams."
    if value.startswith("-"):
        return False, False, "A file target cannot be a command-line option."

    # Opening executable local files is an action that requires explicit consent.
    # Windows backslash paths need their own suffix handling even on Linux CI.
    filename = value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].rstrip(" .")
    suffix = Path(filename).suffix.lower()
    if suffix in _EXECUTABLE_SUFFIXES:
        return True, True, "Opening this file may execute code."
    path = Path(value)
    try:
        if path.is_symlink():
            path = path.resolve(strict=True)
        executable = path.suffix.lower() in _EXECUTABLE_SUFFIXES or (
            os.name == "posix" and path.is_file() and os.access(path, os.X_OK)
        )
    except (OSError, RuntimeError):
        return False, False, "The file target could not be inspected."
    if executable:
        return True, True, "Opening this file may execute code."
    return True, False, ""


def authorize_open_target(target: object, kind: str) -> dict | None:
    """Apply the same target and confirmation policy across launch entry points."""
    valid, needs_confirmation, explanation = inspect_open_target(target, kind)
    if not valid:
        return {"success": False, "status": "unsafe_target", "message": explanation}
    if needs_confirmation:
        return check_action("open_executable", target)
    return None
