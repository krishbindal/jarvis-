"""Cooperative cancellation at foreground command dispatch boundaries."""
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from threading import BoundedSemaphore, Event, Lock, Thread, current_thread


_current: ContextVar[Event | None] = ContextVar("jarvis_command_stop", default=None)


class CommandGate:
    def __init__(self):
        self._lock = Lock()
        self._active: Event | None = None
        self._closed = False
        self._worker: Thread | None = None

    def begin(self) -> Event | None:
        with self._lock:
            if self._closed or self._active is not None:
                return None
            self._active = Event()
            return self._active

    def start_worker(self, active: Event, worker: Thread) -> bool:
        """Serialize worker startup with shutdown so a late command cannot escape."""
        with self._lock:
            if self._closed or active is not self._active:
                return False
            worker.start()
            self._worker = worker
            return True

    def wait_for_worker(self, timeout: float) -> bool:
        """Allow bounded cleanup after cancellation without blocking finish()."""
        with self._lock:
            worker = self._worker
        if worker is None or worker is current_thread():
            return True
        worker.join(timeout)
        return not worker.is_alive()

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


# One active foreground request can coexist with one stopped request still in
# transport. Keep permits until transport exits, including on SDK exceptions.
_provider_slots = BoundedSemaphore(2)
_STOP_CHECK_SECONDS = 0.025


class ProviderStopped(Exception):
    """The foreground command stopped waiting for inference."""


def check_provider_stop() -> None:
    if command_cancelled():
        raise ProviderStopped()


def call_provider(request, *args, **kwargs):
    """Run inference only. Tool dispatch and application updates stay on the caller."""
    active = _current.get()
    if active is None:
        return request(*args, **kwargs)

    while not active.is_set():
        if _provider_slots.acquire(timeout=_STOP_CHECK_SECONDS):
            break
    else:
        raise ProviderStopped()

    outcome = Future()
    done = Event()

    def run():
        try:
            check_provider_stop()
            outcome.set_result(request(*args, **kwargs))
        except BaseException as exc:
            outcome.set_exception(exc)
        finally:
            _provider_slots.release()
            done.set()

    try:
        Thread(target=copy_context().run, args=(run,), name="provider-request", daemon=True).start()
    except BaseException:
        _provider_slots.release()
        raise

    while not done.wait(_STOP_CHECK_SECONDS):
        check_provider_stop()
    check_provider_stop()
    return outcome.result()


def cancelled_result(steps=()) -> dict:
    successes = sum(step.get("success") is True for step in steps)
    return {
        "success": False, "status": "cancelled", "attempted_steps": len(steps),
        "reported_successes": successes,
        "message": f"Command stopped. Tools reported success for {successes} of {len(steps)} dispatched steps.",
    }
