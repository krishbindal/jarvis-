"""Optional local-only still capture with explicit permission and no overwrite."""
from __future__ import annotations

from pathlib import Path, PureWindowsPath
import os
import re
import tempfile
from uuid import uuid4

import config
from core.action_policy import check_action
from core.command_control import cancelled_result, command_cancelled


def capture_photo(filename: str | None = None) -> dict:
    if not config.ALLOW_LOCAL_CAMERA:
        return {"success": False, "status": "disabled", "message": "Local webcam capture is disabled."}
    if filename is None:
        filename = f"capture_{uuid4().hex}.jpg"
    if (not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.jpe?g", filename, re.I)
            or PureWindowsPath(filename).is_reserved()):
        return {"success": False, "status": "invalid_name", "message": "Use a plain JPEG filename."}

    try:
        # Keep private photos outside the working tree. Resolve and display the
        # physical destination before opening the device or creating folders.
        directory = (Path.home() / "Pictures" / "JARVIS").resolve()
        target = directory / filename
        if target.exists() or target.is_symlink():
            return {"success": False, "status": "exists", "message": "Choose a new photo name."}
        denied = check_action("capture_photo", {"Camera": "Default camera (0)", "Save as": str(target)})
        if denied is not None:
            return denied
        if directory.resolve() != directory:
            return {"success": False, "status": "target_changed", "message": "The photo directory changed."}

        import cv2
        if command_cancelled():
            return cancelled_result()
        camera = cv2.VideoCapture(0)
        try:
            if not camera.isOpened():
                return {"success": False, "status": "unavailable", "message": "Default camera unavailable."}
            if command_cancelled():
                return cancelled_result()
            ok, frame = camera.read()
            if not ok or frame is None:
                return {"success": False, "status": "no_frame", "message": "Camera returned no frame."}
        finally:
            camera.release()

        if command_cancelled():
            return cancelled_result()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory, prefix=".jarvis-photo-") as temp:
            staged = Path(temp) / "capture.jpg"
            if not cv2.imwrite(str(staged), frame) or staged.is_symlink():
                return {"success": False, "status": "write_failed", "message": "Could not encode photo."}
            from PIL import Image
            with Image.open(staged) as image:
                if image.format != "JPEG":
                    return {"success": False, "status": "invalid_image", "message": "Expected JPEG output."}
                image.load()
            staged.chmod(0o600)
            if command_cancelled():
                return cancelled_result()
            if directory.resolve() != directory:
                return {"success": False, "status": "target_changed", "message": "The photo directory changed."}
            os.link(staged, target)
        return {"success": True, "status": "file_created", "message": "Saved one local JPEG.", "path": str(target)}
    except FileExistsError:
        return {"success": False, "status": "exists", "message": "Choose a new photo name."}
    except ImportError:
        return {"success": False, "status": "dependency_missing", "message": "Install OpenCV and Pillow for local photos."}
    except Exception:
        # Driver-specific exceptions may contain local device or path details.
        return {"success": False, "status": "capture_failed", "message": "Camera capture or file verification failed."}
