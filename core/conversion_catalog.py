"""Local format choices shared by the command router, dashboard and tools."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil

IMAGE_INPUTS = frozenset({"png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif"})
IMAGE_OUTPUTS = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP", "bmp": "BMP"}
MEDIA_INPUTS = frozenset({"wav", "flac", "ogg", "opus", "m4a", "aac", "mp4", "mov", "mkv", "webm", "avi"})
SOURCES = {
    **{fmt: IMAGE_INPUTS for fmt in IMAGE_OUTPUTS},
    "pdf": IMAGE_INPUTS | {"txt"},
    "txt": {"pdf"},
    "mp3": MEDIA_INPUTS,
}
CONVERSION_ACTIONS = frozenset("convert_to_" + fmt for fmt in SOURCES)


def missing_requirement(source, fmt):
    if fmt == "mp3" and not shutil.which("ffmpeg"):
        return "FFmpeg is missing. Install FFmpeg and restart JARVIS for MP3 conversion."
    if "txt" in (source, fmt):
        try:
            available = importlib.util.find_spec("PySide6.QtPdf") is not None
        except ImportError:
            available = False
        if not available:
            return "Text and PDF conversion requires PySide6 with QtPdf."
    if fmt == "webp":
        from PIL import features
        if not features.check("webp"):
            return "This Pillow installation lacks WebP support."
    return ""


def output_choices(path):
    source = Path(path).suffix.lower().lstrip(".")
    canonical = "jpg" if source == "jpeg" else source
    return [fmt for fmt, inputs in SOURCES.items() if source in inputs and fmt != canonical
            and not missing_requirement(source, fmt)]


def conversion_help(_target=""):
    lines = ["Choose Convert file, select a source and format, then review the command and press Run Task.",
             "A new file is saved alongside the original after approval."]
    for name in ("photo.png", "photo.jpg", "notes.txt", "document.pdf", "clip.mp4"):
        outputs = output_choices(name)
        if outputs:
            lines.append(f"{name} → {', '.join(outputs).upper()}")
    for source, fmt in (("mp4", "mp3"), ("pdf", "txt"), ("png", "webp")):
        reason = missing_requirement(source, fmt)
        if reason:
            lines.append(reason)
    if not missing_requirement("pdf", "txt"):
        lines.append('Try Extract pages 1,3-5 from "report.pdf" to TXT.')
    lines.append("PDF text extraction requires selectable text. Animated images and Office documents are unsupported.")
    return {"success": True, "status": "conversion_options", "message": "\n".join(lines)}
