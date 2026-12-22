"""Explicit, evidence-based n8n webhook submission.

HTTP acceptance proves only that the configured endpoint accepted a request,
not that a workflow, smart-home device, or downstream automation completed.
"""
from __future__ import annotations

from typing import Any, Dict
from executor.n8n_executor import submit_webhook

from core.skill_policy import skill_entry

SKILL_NAME = "automation"
SKILL_DESCRIPTION = "Submit a requested event to a configured n8n webhook (no execution verification)"
SKILL_PATTERNS = [
    r"trigger\s+(?:the\s+)?(workflow|macro|automation)\s*(.*)?$",
    r"turn\s+(on|off)\s+(?:the\s+)?(.*)$",
    r"start\s+(?:the\s+)?(?:workflow|macro|n8n)\s*(.*)?$",
    r"(search|download|find)\s+(?:for\s+)?(?:a\s+)?ringtone",
    r"surf\s+(?:the\s+)?web\s+and\s+search\s+for\s+(.+)$",
]

_MAX_COMMAND_CHARS = 2000


@skill_entry(SKILL_NAME)
def execute(target: str, extra: Dict[str, Any] = None) -> Dict[str, Any]:
    if not isinstance(target, str) or not target.strip() or len(target) > _MAX_COMMAND_CHARS:
        return {
            "success": False, "status": "invalid_command",
            "message": f"Webhook command must be 1–{_MAX_COMMAND_CHARS} characters.",
        }
    if extra is None:
        extra = {}
    if not isinstance(extra, dict):
        return {"success": False, "status": "invalid_parameters", "message": "Webhook extra parameters must be an object."}
    return submit_webhook({"command": target.strip(), "extra_context": extra})
