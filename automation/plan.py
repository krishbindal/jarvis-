from __future__ import annotations

"""Shared data structures for universal automation plans."""

from dataclasses import dataclass, field
from typing import Any, Dict, List

from core.tool_identity import tool_identity
from core.app_names import resolve_app
from core.target_safety import inspect_open_target
from executor.desktop_input import supports_keyboard_text

ALLOWED_AUTOMATION_ACTIONS = {
    "open_app",
    "open_url",
    "search",
    "click",
    "type",
    "scroll",
    "download",
}


AUTOMATION_SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {"type": "array", "maxItems": 6, "items": {
            "type": "object", "properties": {
                "action": {"enum": sorted(ALLOWED_AUTOMATION_ACTIONS)},
                "target": {"type": "string"},
                "app": {"type": "string"},
            }, "required": ["action", "target"], "additionalProperties": False,
        }},
        "message": {"type": "string"},
    },
    "required": ["steps", "message"],
    "additionalProperties": False,
}


@dataclass
class AutomationStep:
    """A single planned automation action."""

    action: str
    target: str = ""
    app: str = ""
    tool: str = ""
    reason: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to a serializable dict for logging/telemetry."""
        return {
            "action": self.action,
            "target": self.target,
            "app": self.app,
            "tool": self.tool,
            "reason": self.reason,
            "meta": self.meta,
        }


@dataclass
class AutomationPlan:
    """Structured representation of a user intent and actionable steps."""

    goal: str
    steps: List[AutomationStep] = field(default_factory=list)
    source: str = "fallback"
    raw: str = ""
    message: str = ""
    status: str = ""

    def is_actionable(self) -> bool:
        return bool(self.steps) and not self.status

    def summary(self) -> str:
        return f"{len(self.steps)} step(s) from {self.source}"


def _text_field(data, *names, preserve=False, allow_integer=False):
    values = [data[name] for name in names if name in data]
    if allow_integer:
        values = [str(value) if type(value) is int else value for value in values]
    if any(not isinstance(value, str) for value in values):
        raise ValueError("Expected text in automation plan")
    values = [value if preserve else value.strip() for value in values if value != ""]
    if len(set(values)) > 1:
        raise ValueError("Conflicting field aliases in automation plan")
    return values[0] if values else ""


def normalize_plan(data: Dict[str, Any], source: str = "llm", raw: str = "") -> AutomationPlan:
    """Validate a complete provider proposal before admitting any step."""
    if not isinstance(data, dict) or set(data) - {"goal", "intent", "task", "steps", "message", "say"}:
        raise ValueError("Invalid automation plan fields")
    proposed = data.get("steps")
    if not isinstance(proposed, list) or len(proposed) > 6:
        raise ValueError("Expected up to six automation steps")
    plan = AutomationPlan(goal=_text_field(data, "goal", "intent", "task"), source=source, raw=raw,
                          message=_text_field(data, "message", "say"))
    if plan.message.endswith("?"):
        # A proposal that still needs the user cannot authorize its own tools.
        plan.status = "clarification_required"
        return plan

    plan.message = ""
    seen = set()
    for step in proposed:
        if not isinstance(step, dict) or set(step) - {
                "action", "tool", "app", "target", "input", "value", "reason", "why", "meta"}:
            raise ValueError("Invalid automation step fields")
        action = _text_field(step, "action", "tool")
        if action not in ALLOWED_AUTOMATION_ACTIONS:
            raise ValueError("Unsupported automation action")
        app = _text_field(step, "app")
        target = _text_field(step, "target", "input", "value", preserve=action == "type", allow_integer=action == "scroll")
        reason = _text_field(step, "reason", "why")
        meta = step.get("meta", {})
        if not isinstance(meta, dict):
            raise ValueError("Invalid automation metadata")
        if action == "open_app" and not (app or target):
            raise ValueError("An application name is required")
        if action in {"search", "open_url", "download", "type"} and not target:
            raise ValueError("Missing automation target")
        if action == "open_app" and app and target and resolve_app(app) != resolve_app(target):
            raise ValueError("Conflicting application targets")
        if action in {"open_url", "download"} and not inspect_open_target(target, "url")[0]:
            raise ValueError("Invalid web address")
        if action == "type" and not supports_keyboard_text(target):
            raise ValueError("Unsupported keyboard operand")
        key = tool_identity(action, (app or target) if action == "open_app" else target)
        if action in {"open_url", "search"}:
            key += (resolve_app(app),)
        if key in seen:
            raise ValueError("Repeated automation step")
        seen.add(key)
        plan.steps.append(AutomationStep(action=action, target=target, app=app, tool=action, reason=reason, meta=meta))
    return plan
