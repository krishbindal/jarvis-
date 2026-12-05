"""
JARVIS-X Phase 16: Multimodal Vision Provider (The "Eyes")

Background service that periodically captures the screen and uses
the configured Gemini model to summarize the user's current activity.
This context is injected into AI prompts for proactive intelligence.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

import config

from PIL import Image

from brain.screen_observation import ScreenUnavailable, analyze_image, observe_screen
from core.command_control import ProviderStopped
from utils.logger import get_logger

logger = get_logger(__name__)

# How often to scan (seconds)
DEFAULT_SCAN_INTERVAL = 60
_STARTUP_DELAY = 5
_ERROR_BACKOFF = 300
NO_VISUAL_CONTEXT = "No visual context yet."

VISION_PROMPT = """You are observing a user's desktop screen. In 2-3 sentences, describe:
1. What application is in the foreground (e.g., VS Code, Chrome, Slack, Terminal).
2. What the user appears to be working on (e.g., coding in Python, browsing documentation, chatting).
3. Any notable details (error messages, file names, URLs visible).

Be concise and factual. Do NOT invent information you can't see."""


class VisionProvider:
    """Background screen observer using the configured vision model."""

    def __init__(self, interval: int = DEFAULT_SCAN_INTERVAL, event_bus=None) -> None:
        self._interval = interval
        self._run: threading.Event | None = None
        self._observation: threading.Event | None = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Condition()
        self._last_summary: str = NO_VISUAL_CONTEXT
        self._last_capture_time: float = 0.0
        self._events = event_bus
        
        if self._events:
            self._events.subscribe("system_shutdown", self.stop)

    @property
    def last_summary(self) -> str:
        with self._lock:
            if not config.ALLOW_CLOUD_VISION or time.monotonic() - self._last_capture_time >= self._interval:
                return NO_VISUAL_CONTEXT
            return self._last_summary

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._run is not None

    def start(self) -> None:
        """Request an observing session. At most one worker owns the capture loop."""
        if not config.ALLOW_CLOUD_VISION or not config.GEMINI_API_KEY:
            logger.info("[VISION] Enable cloud vision and configure Gemini to start observation.")
            return
        with self._lock:
            if self._run is not None:
                return
            self._run = threading.Event()
            self._lock.notify_all()
            if self._thread is None:
                self._thread = threading.Thread(target=self._worker, name="vision-provider", daemon=True)
                try:
                    self._thread.start()
                except Exception:
                    self._thread = None
                    self._run = None
                    raise

    def stop(self) -> None:
        with self._lock:
            if self._run is not None:
                self._run.set()
                self._run = None
            if self._observation is not None:
                self._observation.set()
            self._last_summary = NO_VISUAL_CONTEXT
            worker = self._thread
            if worker is not None and worker is not threading.current_thread():
                # A concurrent restart takes ownership of the single worker.
                # Stop need only wait for shutdown of the session it signalled.
                self._lock.wait_for(lambda: self._thread is not worker or self._run is not None, timeout=2)

    def capture_now(self) -> str:
        """Force a fresh observation independently of the periodic schedule."""
        try:
            return self._observe()
        except ScreenUnavailable as exc:
            return str(exc)

    def _worker(self) -> None:
        # A restart during native capture or transport leaves the new session
        # here for the same worker. The stopped session cannot resume polling.
        while True:
            with self._lock:
                run = self._run
                if run is None:
                    self._thread = None
                    self._lock.notify_all()
                    return
            try:
                self._loop(run)
            except Exception as exc:
                logger.error("[VISION] Observer exited (%s)", type(exc).__name__)
            finally:
                with self._lock:
                    if self._run is run:
                        self._run = None

    def _loop(self, run: threading.Event) -> None:
        if run.wait(_STARTUP_DELAY):
            return
        from utils.resource_manager import get_resource_manager
        manager = get_resource_manager()
        failures = 0
        while not run.is_set():
            try:
                self._observe(run)
                failures = 0
            except Exception as exc:
                if run.is_set():
                    return
                failures += 1
                logger.warning("[VISION] Observation failed (attempt %d, %s)", failures, type(exc).__name__)
            if failures >= 5:
                failures = 0
                delay = _ERROR_BACKOFF
            else:
                delay = self._interval * manager.get_throttle_level()
            if run.wait(delay):
                return

    def _observe(self, run: threading.Event | None = None) -> str:
        with self._lock:
            if run is not None and run.is_set():
                raise ScreenUnavailable("This observation session has ended.")
            if self._observation is not None:
                self._observation.set()
            observation = threading.Event()
            self._observation = observation
            self._last_capture_time = time.monotonic()
            self._last_summary = NO_VISUAL_CONTEXT
        summary = observe_screen(VISION_PROMPT, discarded=observation)
        with self._lock:
            if observation.is_set():
                raise ScreenUnavailable("This screen observation is no longer current.")
            self._last_summary = summary
        return summary

    def find_element(self, element_description: str) -> Optional[tuple[int, int]]:
        """
        Use Vision to find the (x, y) coordinates of a UI element.
        Returns scaled (x, y) for the current screen resolution.
        """
        if not config.ALLOW_CLOUD_VISION or not config.GEMINI_API_KEY:
            return None

        try:
            import mss
            with mss.mss() as sct:
                # Capture the primary monitor for UI interaction
                monitor = sct.monitors[1]
                screenshot = sct.grab(monitor)
                real_width = monitor["width"]
                real_height = monitor["height"]

            img = Image.frombytes("RGB", screenshot.size, screenshot.bgra, "raw", "BGRX")
            
            prompt = f"""Analyze this screenshot. Find the [x, y] center coordinates of: {element_description}.
            Return ONLY a JSON object: {{"x": 0-1000, "y": 0-1000}}. 
            Example: {{"x": 500, "y": 500}} for the exact center.
            If not visible, return {{"x": -1, "y": -1}}."""

            text = analyze_image(img, prompt)
            # Extract JSON
            import re, json
            match = re.search(r'\{.*\}', text, re.DOTALL)
            if not match:
                logger.warning("[VISION] Element lookup returned invalid JSON")
                return None

            coords = json.loads(match.group())
            if not all(type(coords.get(axis)) in (int, float) and 0 <= coords[axis] <= 1000 for axis in ("x", "y")):
                return None

            # Scale to real resolution
            final_x = min(real_width - 1, int((coords["x"] / 1000.0) * real_width)) + monitor["left"]
            final_y = min(real_height - 1, int((coords["y"] / 1000.0) * real_height)) + monitor["top"]

            logger.debug("[VISION] Element location returned")
            return (final_x, final_y)

        except ProviderStopped:
            raise
        except Exception as e:
            logger.error("[VISION] Element lookup failed (%s)", type(e).__name__)
            return None


# Global singleton
_provider: Optional[VisionProvider] = None
_provider_lock = threading.Lock()


def get_vision_provider(event_bus=None) -> VisionProvider:
    """Return the global VisionProvider singleton."""
    global _provider
    with _provider_lock:
        if _provider is None:
            _provider = VisionProvider(event_bus=event_bus)
        elif event_bus is not None and event_bus is not _provider._events:
            if _provider._events is not None:
                _provider._events.unsubscribe("system_shutdown", _provider.stop)
            _provider._events = event_bus
            event_bus.subscribe("system_shutdown", _provider.stop)
        return _provider


def get_visual_context() -> str:
    """Convenience function to get the latest visual context summary."""
    provider = get_vision_provider()
    return provider.last_summary
