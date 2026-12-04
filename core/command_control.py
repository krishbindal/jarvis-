"""Cooperative cancellation at foreground command dispatch boundaries."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock


_current: ContextVar[Event | None] = ContextVar("jarvis_command_stop", default=None)


class CommandGate:
    def __init__(self):
        self._lock = Lock()
        self._active: Event | None = None
        self._closed = False

    def begin(self) -> Event | None:
        with self._lock:
            if self._closed or self._active is not None:
                return None
            self._active = Event()
            return self._active

    def interrupt(self) -> None:
        with self._lock:
            if self._active is not None:
                self._active.set()

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._active is not None:
                self._active.set()

    def finish(self, active: Event) -> None:
        with self._lock:
            if self._active is active:
                self._active = None


@contextmanager
def command_scope(active: Event):
    binding = _current.set(active)
    try:
        yield
    finally:
        _current.reset(binding)


def command_cancelled() -> bool:
    active = _current.get()
    return active is not None and active.is_set()


def cancelled_result(steps=()) -> dict:
    successes = sum(step.get("success") is True for step in steps)
    return {
        "success": False, "status": "cancelled", "attempted_steps": len(steps),
        "reported_successes": successes,
        "message": f"Command stopped. Tools reported success for {successes} of {len(steps)} dispatched steps.",
    }
