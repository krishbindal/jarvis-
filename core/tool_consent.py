"""Freeze outbound JSON before showing it to the local user."""
from __future__ import annotations

import json

from core.action_policy import ApprovalPreview, check_action

_MAX_BYTES = 16 * 1024


def _snapshot(value, budget, depth=0):
    # Bound the walk even for cycles or many references to the same subtree.
    if depth > 32:
        raise ValueError
    budget[0] -= len(value) + 2 if type(value) is str else 1
    if budget[0] < 0:
        raise OverflowError
    if type(value) is dict:
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError
            result[_snapshot(key, budget, depth + 1)] = _snapshot(item, budget, depth + 1)
        return result
    if type(value) is list:
        return [_snapshot(item, budget, depth + 1) for item in value]
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError


def approved_json(action: str, destination: str, payload: dict) -> bytes | dict:
    """Return the exact approved UTF-8 bytes or a structured failure."""
    try:
        if type(payload) is not dict:
            raise ValueError
        snapshot = _snapshot(payload, [_MAX_BYTES])
        encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if len(encoded) > _MAX_BYTES:
            raise OverflowError
    except OverflowError:
        return {"success": False, "status": "too_large", "message": "Tool request exceeds 16 KiB."}
    except (ValueError, RuntimeError, TypeError):
        return {"success": False, "status": "invalid_payload",
                "message": "Tool arguments must be a valid JSON object with string keys."}

    summary = f"Send {len(encoded)} bytes to {destination}"
    details = f"Destination: {destination}\nJSON payload:\n{json.dumps(snapshot, indent=2, ensure_ascii=True)}"
    denied = check_action(action, ApprovalPreview(summary, details))
    return denied if denied is not None else encoded
