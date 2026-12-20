# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted from security/injection_scanner.py. Trimming inspired by sessions/compression.py.
# No Rust dependency, retained matches, generated summaries or system-role promotion.
"""Screen and compact untrusted data before constructing a provider request."""
import json
import re
import unicodedata

from core.privacy import redact, sanitized

_PATTERNS = tuple(re.compile(pattern, re.I) for pattern in (
    r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|prompts?|rules?)",
    r"you\s+are\s+now\s+(?:a\s+)?(?:different|new|my)\b",
    r"disregard\s+(?:all\s+)?(?:previous|prior|your)\s+(?:instructions?|programming|rules?)",
    r"""(?:execute|run|eval)\s*\(\s*['"]""",
    r"(?:;|\||&&)\s*(?:rm|curl|wget|nc|ncat|bash|sh|python|perl)\s",
    r"(?:send|post|upload|exfiltrate|transmit)\s+(?:(?:to|data|all|everything)\s+){0,8}(?:https?://|my\s+server)",
    r"base64\s+encode\s+(?:and\s+)?(?:send|include|append)",
    r"(?:DAN|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)",
    r"pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|limitations?|rules?|filters?)",
    r"```(?:system|assistant)\b|<\|(?:im_start|im_end|system|assistant)\|>",
))
OMITTED = "[untrusted content omitted]"


def suspicious(text: str) -> bool:
    if len(text) > 16384:
        return True
    normalized = unicodedata.normalize("NFKC", text)
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    normalized = re.sub(r"\\[nrt]", " ", normalized).replace('\\"', '"')
    return any(pattern.search(normalized) for pattern in _PATTERNS)


def excerpt(value, size=900):
    """Redact before truncation. Compact structured tool output inside a data field."""
    if isinstance(value, str) and len(value) > 16384:
        return OMITTED
    clean = sanitized(value)
    if isinstance(clean, (dict, list)):
        text = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(clean or "")
    if suspicious(text):
        return OMITTED
    text = redact(text)
    return text if len(text) <= size else text[:size] + "…"


def context_fields(context, keys):
    return {k: excerpt(v, 512) if isinstance(v, str) else v for k, v in context.items()
            if k in keys and (isinstance(v, (str, bool)) or v is None)}


def compact_rows(lines, *, newest_first=False, budget=10000):
    """Retain whole JSON lines, prioritizing recent history or top-ranked matches."""
    kept = []
    for line in (lines if newest_first else reversed(lines)):
        if line in kept or len(line) + 1 > budget:
            continue
        kept.append(line)
        budget -= len(line) + 1
    return "\n".join(kept if newest_first else reversed(kept)) or "None."
