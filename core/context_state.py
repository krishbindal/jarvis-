from __future__ import annotations

"""Thread-safe global context for cross-command continuity."""

from dataclasses import dataclass
import threading
import time
from typing import Dict, Optional

from brain.research_evidence import ResearchSession
from core.app_names import resolve_app
from core.command_control import command_cancelled
from core.execution_evidence import normalize_executor_result
from utils.system_context import get_active_window_title, get_active_process_name


@dataclass(frozen=True)
class _TargetQuestion:
    operation: str
    source: str
    expires: float
    number: int


class ContextState:
    """Stores coarse session context to enable follow-up reasoning."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending_target: _TargetQuestion | None = None
        self._question_number = 0
        # Private to direct commands. Excluded from snapshots sent to planners.
        self.research = ResearchSession()
        self._state: Dict[str, Optional[str]] = {
            "current_app": None,
            "current_url": None,
            "last_action": None,
            "last_user_intent": None,
            "last_result_message": None,
            "last_result_status": None,
            "task_in_progress": False,
        }

    def snapshot(self) -> Dict[str, Optional[str]]:
        with self._lock:
            snap = dict(self._state)
        snap["active_window"] = get_active_window_title()
        snap["active_process"] = get_active_process_name()
        return snap

    def ask_for_target(self, operation: str, source: str) -> None:
        if source in {"text", "voice"} and operation in {"open", "close", "type", "explain", "download_file", "download_video"}:
            with self._lock:
                if command_cancelled():
                    return
                self._question_number += 1
                self._pending_target = _TargetQuestion(operation, source, time.monotonic() + 120, self._question_number)

    def cancel_target_question(self) -> None:
        with self._lock:
            self._pending_target = None

    def _live_question(self, source: str) -> _TargetQuestion | None:
        # Caller holds the context lock.
        pending = self._pending_target
        if pending and time.monotonic() >= pending.expires:
            self._pending_target = None
            return None
        return pending if pending and pending.source == source else None

    def voice_question_number(self) -> int | None:
        """Identify the active voice question when a new utterance starts."""
        with self._lock:
            pending = self._live_question("voice")
            return pending.number if pending else None

    def take_target_question(self, source: str, *, number: int | None = None) -> str | None:
        """Consume a question once, optionally requiring the one heard at activation."""
        with self._lock:
            pending = self._live_question(source)
            if pending is None or (number is not None and pending.number != number):
                return None
            self._pending_target = None
            return pending.operation

    def set_intent(self, intent: str) -> None:
        with self._lock:
            self._state["last_user_intent"] = intent

    def update_after_action(self, action: str, target: str, extra: Optional[dict], exec_result: Optional[dict]) -> None:
        with self._lock:
            self._state["last_action"] = action
            outcome = normalize_executor_result(exec_result, action)
            self._state["last_result_message"] = outcome["message"]
            self._state["last_result_status"] = outcome["status"]
            if outcome["status"] == "app_launch_requested":
                # Neither the old app nor the intended one is a safe follow-up target.
                self._state["current_app"] = None
                self._state["current_url"] = None
                return
            if not outcome["success"]:
                self._state["task_in_progress"] = False
                return
            if action == "open_app" or (action == "skill:instagram" and outcome["status"] == "app_window_observed"):
                self._state["current_app"] = outcome.get("app_used", target)
                self._state["current_url"] = None
            elif action in ("open_dynamic", "open_url", "search"):
                self._state["current_app"] = outcome.get("app_used", (extra or {}).get("app"))
                resolved = (extra or {}).get("resolved_url") or target
                self._state["current_url"] = (
                    resolved if isinstance(resolved, str) and resolved.lower().startswith(("http://", "https://"))
                    else None
                )
            elif action == "kill_process" and self._state["current_app"]:
                killed = target.casefold().removesuffix(".exe")
                if killed == resolve_app(self._state["current_app"]).removesuffix(".exe"):
                    self._state["current_app"] = None
                    self._state["current_url"] = None

    def set_task(self, value: bool) -> None:
        with self._lock:
            self._state["task_in_progress"] = value

    @property
    def current_app(self) -> Optional[str]:
        with self._lock:
            return self._state.get("current_app")

    @property
    def current_url(self) -> Optional[str]:
        with self._lock:
            return self._state.get("current_url")

    def has_active_context(self) -> bool:
        with self._lock:
            return bool(self._state.get("current_app") or self._state.get("current_url"))

    @property
    def task_in_progress(self) -> bool:
        with self._lock:
            return bool(self._state.get("task_in_progress"))

    @property
    def last_action(self) -> Optional[str]:
        with self._lock:
            return self._state.get("last_action")

    @property
    def last_user_intent(self) -> Optional[str]:
        with self._lock:
            return self._state.get("last_user_intent")

    def clear(self) -> None:
        """Reset all context state to defaults."""
        with self._lock:
            self._pending_target = None
            self._state = {
                "current_app": None,
                "current_url": None,
                "last_action": None,
                "last_user_intent": None,
                "last_result_message": None,
                "last_result_status": None,
                "task_in_progress": False,
            }
