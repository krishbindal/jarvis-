"""Conservative checks for untrusted AI-proposed open targets."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

_DANGEROUS_SCHEMES = (
    "javascript:", "data:", "vbscript:", "shell:", "ms-settings:",
    "powershell:", "command:", "ms-excel:", "ms-word:",
)
_EXECUTABLE_SUFFIXES = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse",
    ".msi", ".scr", ".com", ".lnk", ".hta",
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
    if value.startswith("-"):
        return False, False, "A file target cannot be a command-line option."
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", value) and not re.match(r"^[a-zA-Z]:[/\\]", value):
        return False, False, "A file target must be a filesystem path."

    # Opening executable local files is an action that requires explicit consent.
    # Windows backslash paths need their own suffix handling even on Linux CI.
    filename = value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix in _EXECUTABLE_SUFFIXES:
        return True, True, "Opening this file may execute code."
    return True, False, ""
