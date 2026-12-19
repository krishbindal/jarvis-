# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Modified for JARVIS. Extended credential patterns and bounded nested redaction.
"""Minimize text sent to model providers, conversation storage and application logs."""
from __future__ import annotations

import re

_CREDENTIAL_PATTERNS = (
    ("header", re.compile(r"(?<![\w-])(?:authorization|proxy-authorization|cookie|set-cookie)\s*:[^\r\n]+", re.I)),
    ("bearer", re.compile(r"Bearer\s+[a-z0-9_.~+/=-]+", re.I)),
    ("api_key", re.compile(r"(?:sk-|gsk_|AIza)[a-zA-Z0-9_-]{20,}", re.I)),
    ("aws_key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}", re.I)),
    ("github_token", re.compile(r"(?:gh[pousr]_|github_pat_)[a-z0-9_]{20,}", re.I)),
    ("slack_token", re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}", re.I)),
    ("url_credentials", re.compile(r"https?://[^\s/@]+:[^\s/@]+@", re.I)),
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)),
)

_FIELD = r"(?:[a-z0-9_]{1,48}_)?(?:api[-_ ]?key|pass(?:word|wd)?|token|secret|authorization|cookie|client_secret)"
_SECRET_FIELD = re.compile(_FIELD, re.I)
_ASSIGNMENT = re.compile(
    r"""(?<![\w-])""" + _FIELD + r"""["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;&}]+)""", re.I
)


def redact(text: str) -> str:
    """Apply before truncation, including to old history. Never rewrite tool arguments."""
    for label, pattern in _CREDENTIAL_PATTERNS:
        text = pattern.sub(f"[REDACTED:{label}]", text)
    return _ASSIGNMENT.sub("[REDACTED:field]", text)


def sanitized(value, depth=0):
    """Create a separate JSON-compatible representation for storage or model context."""
    if depth > 12:
        return "[omitted]"
    if isinstance(value, dict):
        return {redact(str(k)): "[REDACTED]" if _SECRET_FIELD.fullmatch(str(k)) else sanitized(v, depth + 1)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitized(v, depth + 1) for v in value]
    if value is None or type(value) in (bool, int, float):
        return value
    return redact(str(value))
