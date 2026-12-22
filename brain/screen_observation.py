"""Capture current pixels in memory and describe only the supplied image."""
import os
from pathlib import Path
import tempfile
from threading import Event

import config
from core.privacy import redact
from PIL import Image

from brain.provider_config import VISION_MODEL
from brain.providers.gemini import generate_content
from core.command_control import ProviderStopped, call_provider, command_cancelled


class ScreenUnavailable(Exception):
    """A current screen observation could not be obtained."""


def _require_cloud_vision():
    if not config.ALLOW_CLOUD_VISION:
        raise ScreenUnavailable("Cloud screen analysis is disabled by privacy settings.")
    if not config.GEMINI_API_KEY:
        raise ScreenUnavailable("A Gemini API key is required for screen analysis.")


def capture_desktop(max_width=1280):
    import mss

    with mss.mss() as screen:
        monitor = screen.monitors[0] if len(screen.monitors) > 2 else screen.monitors[1]
        shot = screen.grab(monitor)
    image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    if max_width is not None and image.width > max_width:
        size = (max_width, max(1, image.height * max_width // image.width))
        image = image.resize(size, Image.LANCZOS)
    return image


def save_screen_image(image: Image.Image, *, snapshot: bool = False) -> Path | None:
    """Publish a complete private PNG. Only the rolling snapshot may be replaced."""
    folder = Path("assets/memory")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False)
    staged = Path(output.name)
    try:
        with output:
            image.save(output, format="PNG", optimize=snapshot)
        if command_cancelled():
            return None
        if snapshot:
            destination = folder / "photo_memory.png"
            staged.replace(destination)
        else:
            destination = folder / f"jarvis_vision_{staged.stem}.png"
            os.link(staged, destination)
        return destination
    finally:
        staged.unlink(missing_ok=True)


def _check_observation(discarded: Event | None):
    if discarded is not None and discarded.is_set():
        raise ScreenUnavailable("This screen observation is no longer current.")


def analyze_image(image, prompt: str, *, discarded: Event | None = None) -> str:
    def request():
        # Consent may have changed while this request waited for capacity.
        _require_cloud_vision()
        _check_observation(discarded)
        return generate_content(config.GEMINI_API_KEY, model=VISION_MODEL, contents=[redact(prompt), image])

    try:
        response = call_provider(request)
        text = response.text
        if isinstance(text, str) and text.strip():
            return text.strip()
    except (ScreenUnavailable, ProviderStopped):
        raise
    except Exception as exc:
        raise ScreenUnavailable("The vision provider could not describe the screen.") from exc
    raise ScreenUnavailable("The vision provider returned no screen description.")


def observe_screen(prompt: str, *, discarded: Event | None = None) -> str:
    _require_cloud_vision()
    _check_observation(discarded)
    try:
        image = capture_desktop()
    except Exception as exc:
        raise ScreenUnavailable("Current screen capture failed.") from exc
    return analyze_image(image, prompt, discarded=discarded)


def describe_current_screen(prompt: str = "") -> dict:
    """Answer an on-demand request after capture and cloud-sharing checks."""
    from core.action_policy import ApprovalPreview, check_action
    from core.command_control import cancelled_result
    try:
        _require_cloud_vision()
        request = prompt or "Describe what is visible on this screen. State any uncertainty."
        denied = check_action("capture_screen", ApprovalPreview(
            "Send the current screen and question to Gemini? Review Show Details.", request))
        if denied is not None:
            return denied
        text = observe_screen(request)
    except ScreenUnavailable as exc:
        return {"success": False, "status": "unavailable", "message": str(exc)}
    except ProviderStopped:
        return cancelled_result()
    return {"success": True, "status": "description_returned", "message": "Gemini screen description: " + text}
