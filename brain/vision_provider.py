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
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._last_summary: str = NO_VISUAL_CONTEXT
        self._last_capture_time: float = 0.0
        self._consecutive_errors = 0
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
        return self._running

    def start(self) -> None:
        """Start the background vision loop."""
        if not config.ALLOW_CLOUD_VISION:
            logger.info("[VISION] Cloud screenshot upload disabled until JARVIS_ALLOW_CLOUD_VISION=1.")
            return
        if not config.GEMINI_API_KEY:
            logger.warning("[VISION] No GEMINI_API_KEY set — Vision provider disabled.")
            return

        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(target=self._loop, name="vision-provider", daemon=True)
        self._thread.start()
        logger.info("[VISION] Background vision provider started (interval=%ds)", self._interval)

    def stop(self) -> None:
        """Stop the background vision loop."""
        self._running = False
        with self._lock:
            self._last_summary = NO_VISUAL_CONTEXT
            self._last_capture_time = 0.0
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)
        logger.info("[VISION] Vision provider stopped.")

    def capture_now(self) -> str:
        """Force an immediate screen capture and analysis. Returns the summary."""
        return self._capture_and_analyze()

    def _loop(self) -> None:
        """Main background loop."""
        # Initial delay to let the system settle
        time.sleep(5)
        from utils.resource_manager import get_resource_manager
        rm = get_resource_manager()

        while self._running:
            try:
                self._capture_and_analyze()
                self._consecutive_errors = 0
            except Exception as e:
                self._consecutive_errors += 1
                logger.error("[VISION] Capture failed (attempt %d): %s", self._consecutive_errors, e)
                if self._consecutive_errors >= 5:
                    logger.error("[VISION] Too many consecutive failures. Pausing for 5 minutes.")
                    time.sleep(300)
                    self._consecutive_errors = 0

            # Scale interval based on system load
            throttle = rm.get_throttle_level()
            effective_interval = self._interval * throttle
            if throttle > 1.0:
                logger.debug(f"[VISION] Throttling interval to {effective_interval}s due to system load.")
            
            time.sleep(effective_interval)

    def _capture_and_analyze(self) -> str:
        """Take a screenshot and send it to Gemini Flash for analysis."""
        started = time.monotonic()
        with self._lock:
            self._last_capture_time = started
            self._last_summary = NO_VISUAL_CONTEXT
        try:
            summary = observe_screen(VISION_PROMPT)
        except ScreenUnavailable as exc:
            logger.info("[VISION] %s", exc)
            return str(exc)
        with self._lock:
            if self._last_capture_time == started:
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


def get_vision_provider(event_bus=None) -> VisionProvider:
    """Return the global VisionProvider singleton."""
    global _provider
    if _provider is None:
        _provider = VisionProvider(event_bus=event_bus)
    return _provider


def get_visual_context() -> str:
    """Convenience function to get the latest visual context summary."""
    provider = get_vision_provider()
    return provider.last_summary
