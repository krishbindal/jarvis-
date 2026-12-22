"""Fail-closed, one-action-at-a-time user approvals for consequential tools.

An LLM-supplied dictionary field cannot approve an action. Approval responses
are accepted only for outstanding random request IDs, intended to be delivered
from the Qt confirmation dialog. This is an application-level guard, not an
operating-system sandbox against arbitrary Python execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import secrets
import threading
import time
from typing import Any, Dict

from core.conversion_catalog import CONVERSION_ACTIONS
from core.command_control import cancelled_result, command_cancelled
from utils.logger import get_logger

logger = get_logger(__name__)
APPROVAL_TIMEOUT_S = 45

# Default deny: code, webhooks, nontrivial file changes, and system side effects.
CONFIRM_ACTIONS = frozenset({
    "delete_file", "move_file", "copy_file", "rename_file", "create_folder",
    "download_file", "download_video", *CONVERSION_ACTIONS,
    "trigger_n8n", "power_state", "kill_process", "execute_python",
    "open_executable", "share_clipboard", "capture_photo",
    "get_ui_tree", "click_element", "capture_screen", "automation:click", "automation:type", "automation:press_key",
    "automation:download", "stage_skill", "manage_memory", "manage_skill", "manage_reminder", "weather_lookup", "share_search", "select_local_model",
})


def needs_approval(action: str) -> bool:
    return (
        action in CONFIRM_ACTIONS
        or action.startswith("mcp:")
        or action.startswith("skill:")
    )


@dataclass(frozen=True)
class ApprovalPreview:
    """Local dialog text prepared by a trusted executor."""
    summary: str
    details: str


@dataclass
class _Pending:
    deadline: float
    done: threading.Event = field(default_factory=threading.Event)
    allowed: bool = False


class ActionApprovalManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bus = None
        self._ui_ready = False
        self._pending: dict[str, _Pending] = {}

    def configure(self, event_bus) -> None:
        with self._lock:
            self._cancel_locked()
            self._bus = event_bus
            self._ui_ready = False

    def set_ui_ready(self, ready: bool) -> None:
        with self._lock:
            self._ui_ready = bool(ready)
            if not ready:
                self._cancel_locked()

    def prompt_for_keyboard_window(self) -> bool:
        with self._lock:
            bus = self._bus if self._ui_ready else None
        if bus is None:
            return False
        bus.emit("command_progress", {"stage": "keyboard_target",
                                      "text": "Focus the destination window within 8 seconds."})
        return True

    def request(self, action: str, target: Any = "") -> bool:
        if not needs_approval(action):
            return True
        # Never block the Qt event loop waiting for a dialog on the same thread.
        if threading.current_thread() is threading.main_thread():
            logger.warning("[APPROVAL] Denied %s: action called on main thread", action)
            return False
        with self._lock:
            if command_cancelled():
                return False
            if not self._ui_ready or self._bus is None:
                logger.warning("[APPROVAL] Denied %s: no interactive UI", action)
                return False
            ticket = secrets.token_urlsafe(24)
            pending = _Pending(deadline=time.monotonic() + APPROVAL_TIMEOUT_S)
            self._pending[ticket] = pending
            bus = self._bus

        # Do not expose generated scripts or email/clipboard bodies in logs.
        details = ""
        if action == "open_executable" and isinstance(target, str):
            target = {"File": target}
        if isinstance(target, ApprovalPreview):
            summary, details = target.summary, target.details
        elif (action in {"capture_photo", "download_file", "download_video", *CONVERSION_ACTIONS,
                         "open_executable", "copy_file", "move_file", "rename_file", "create_folder", "delete_file",
                       "automation:click", "automation:type", "automation:press_key", "share_clipboard", "click_element", "get_ui_tree"}
                and isinstance(target, dict) and all(isinstance(value, str) for value in target.values())):
            previews = []
            full_values = []
            for label, value in target.items():
                # Keep ordinary Windows paths readable in the prompt. Escape
                # control characters so a filename cannot add a second label.
                readable = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in value)
                preview = readable if len(readable) <= 68 else readable[:30] + "…" + readable[-36:]
                previews.append(f'{label}: "{preview}"')
                full_values.append(f"{label}: {json.dumps(value, ensure_ascii=True)}")
            summary = "\n".join(previews)
            full = "\n".join(full_values)
            if full != summary or len(summary) > 180:
                details = full
        elif action == "execute_python" or action.startswith("skill:system_agent"):
            summary = f"<{len(str(target))} characters of source/instructions>"
            details = json.dumps(str(target), ensure_ascii=True)
        else:
            summary = str(target).replace("\r", " ").replace("\n", " ")[:180]
        try:
            bus.emit("action_approval_requested", {
                "request_id": ticket, "action": action, "summary": summary, "details": details,
            })
        except Exception:
            logger.error("[APPROVAL] Unable to request confirmation", exc_info=True)
        while not pending.done.is_set() and not command_cancelled():
            remaining = pending.deadline - time.monotonic()
            if remaining <= 0:
                break
            pending.done.wait(min(remaining, 0.1))
        with self._lock:
            self._pending.pop(ticket, None)
        bus.emit("action_approval_closed", ticket)
        logger.info("[APPROVAL] %s %s", "Allowed" if pending.allowed else "Denied", action)
        return bool(pending.allowed)

    def is_pending(self, request_id: str) -> bool:
        with self._lock:
            pending = self._pending.get(request_id)
            return bool(pending and not pending.done.is_set() and time.monotonic() < pending.deadline)

    def respond(self, request_id: str, allowed: bool) -> bool:
        """Called by the trusted Qt dialog after a user click."""
        with self._lock:
            pending = self._pending.get(request_id)
            if pending is None or pending.done.is_set() or time.monotonic() >= pending.deadline:
                return False
            pending.allowed = allowed is True
            pending.done.set()
            return True

    def cancel_all(self) -> None:
        with self._lock:
            self._cancel_locked()

    def _cancel_locked(self) -> None:
        for pending in self._pending.values():
            pending.allowed = False
            pending.done.set()
        self._pending.clear()



_manager = ActionApprovalManager()


def get_action_approvals() -> ActionApprovalManager:
    return _manager


def check_action(action: str, target: Any = "") -> Dict[str, Any] | None:
    """Return a denial payload or None if the action can proceed."""
    if command_cancelled():
        return cancelled_result()
    if not needs_approval(action):
        return None
    approved = get_action_approvals().request(action, target)
    if command_cancelled():
        return cancelled_result()
    if approved:
        return None
    return {
        "success": False,
        "status": "approval_required",
        "message": f"{action} was not approved. Open Jarvis and explicitly confirm the action to proceed.",
    }
