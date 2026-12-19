"""Safe, bounded media conversions that never overwrite existing files."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import sys
from functools import partial
from typing import Dict

from PIL import Image, ImageOps, UnidentifiedImageError

from core.conversion_catalog import IMAGE_OUTPUTS, SOURCES, missing_requirement
from core.target_safety import inspect_open_target
from core.file_policy import is_sensitive_file
from executor.pdf_text_worker import parse_pages

from core.action_policy import check_action
from core.command_control import cancelled_result, command_cancelled
from utils.logger import get_logger

logger = get_logger(__name__)
_TIMEOUT_SECONDS = 120
_MAX_COLLISIONS = 1000


def _resolve(path: str) -> Path:
    if not isinstance(path, str) or not path.strip():
        raise ValueError("A nonempty file path is required.")
    if not inspect_open_target(path, "file")[0]:
        raise ValueError("Use a local file path.")
    resolved = Path(path).expanduser().resolve()
    if resolved.as_posix().startswith("//"):
        raise ValueError("Choose a local file.")
    return resolved


def _unique_completed_file(temporary_output: Path, desired: Path) -> Path:
    """Hard-link a finished file without overwriting, on the same filesystem."""
    if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
        raise ValueError("Converter returned without a nonempty output file.")
    for number in range(_MAX_COLLISIONS):
        destination = desired if number == 0 else desired.with_name(f"{desired.stem} ({number}){desired.suffix}")
        try:
            # os.link fails with FileExistsError atomically if a destination was
            # created after an earlier check. Never use ffmpeg -y or replace().
            os.link(temporary_output, destination)
            return destination
        except FileExistsError:
            continue
    raise FileExistsError("No available output filename after 1000 attempts.")


def _failure(status, message):
    return {"success": False, "status": status, "message": message}


def _identity(source):
    info = source.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _image(source, output, fmt):
    with Image.open(source, formats=("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")) as image:
        if image.width * image.height > 30_000_000 or getattr(image, "n_frames", 1) != 1:
            return _failure("unsupported", "Choose a single still image up to 30 megapixels.")
        ImageOps.exif_transpose(image, in_place=True)
        rgba = image.convert("RGBA")
        if fmt in {"pdf", "jpg", "bmp"}:
            canvas = Image.new("RGB", rgba.size, "white")
            canvas.paste(rgba, mask=rgba.getchannel("A"))
        else:
            canvas = rgba
        canvas.info.clear()
        if fmt == "pdf":
            canvas.save(output, "PDF", resolution=100.0)
        else:
            canvas.save(output, IMAGE_OUTPUTS[fmt])
            with Image.open(output) as check:
                if check.format != IMAGE_OUTPUTS[fmt] or check.size != canvas.size:
                    return _failure("output_unverified", "The encoded image failed validation.")
                check.load()
    return None


def _document(source, output, pages=None):
    worker = Path(__file__).with_name("pdf_text_worker.py").resolve()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    command = [sys.executable, "-I", "-X", "utf8", str(worker), str(source), str(output)]
    if pages is not None:
        command.append(pages)
    proc = subprocess.run(command,
                          env=env, cwd=output.parent, timeout=45, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if proc.returncode == 3:
        return _failure("too_large", "Choose up to 1 MB of UTF-8 text or a PDF up to 300 pages and 2 million characters.")
    if proc.returncode == 5:
        return _failure("invalid_pages", "The requested pages are outside this PDF. Check the page count.")
    if proc.returncode == 4:
        return _failure("no_text", "No usable text found. Scanned PDFs need OCR.")
    if proc.returncode:
        return _failure("conversion_failed", "Use plain UTF-8 text or a readable, unencrypted PDF with selectable text.")
    return None


def _mp3(source, output):
    import shutil
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return _failure("unavailable", "Install FFmpeg and restart JARVIS for MP3 conversion.")
    command = [ffmpeg, "-hide_banner", "-nostdin", "-n", "-protocol_whitelist", "file",
               "-i", str(source), "-vn", "-acodec", "libmp3lame", str(output)]
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            check=False, timeout=_TIMEOUT_SECONDS)
    if result.returncode:
        return _failure("conversion_failed", "FFmpeg could not convert this audio or video.")
    return None


def _convert(file_path, *, fmt, pages=None):
    try:
        source = _resolve(file_path)
        if not source.is_file():
            return _failure("not_found", "Select an existing local file with Convert file or supply its full path.")
        if is_sensitive_file(Path(file_path).expanduser()) or is_sensitive_file(source.with_suffix("." + fmt)):
            return _failure("denied", "Choose a file without a protected credential or key name.")
        identity = _identity(source)
        preview = {"Source": str(source), "Format": fmt.upper(), "Save in": str(source.parent)}
        if pages is not None:
            if fmt != "txt" or source.suffix.casefold() != ".pdf":
                return _failure("invalid_pages", "Page selection requires a PDF with selectable text.")
            try:
                parse_pages(pages)
            except ValueError:
                return _failure("invalid_pages", "Use page numbers from 1 through 300, for example 1,3-5.")
            pages = pages.replace(" ", "").replace("\t", "")
            preview["Pages"] = pages
        denied = check_action("convert_to_" + fmt, preview)
        if denied is not None:
            return denied
        if command_cancelled():
            return cancelled_result()
        if source.resolve(strict=True) != source or _identity(source) != identity:
            return _failure("target_changed", "The source changed during approval. Review it again.")
        ext = source.suffix.lower().lstrip(".")
        if ext not in SOURCES[fmt] or fmt == ext or (ext == "jpeg" and fmt == "jpg"):
            return _failure("unsupported", "That conversion is unsupported. Ask for file conversions to see available formats.")
        if fmt != "mp3" and identity[2] > 64 * 1024 * 1024:
            return _failure("too_large", "Choose an image or document up to 64 MB.")
        reason = missing_requirement(ext, fmt)
        if reason:
            return _failure("unavailable", reason)
        with tempfile.TemporaryDirectory(prefix=".jarvis-convert-", dir=source.parent) as temp:
            output = Path(temp) / ("converted." + fmt)
            if fmt == "mp3":
                failure = _mp3(source, output)
            elif "txt" in (ext, fmt):
                failure = _document(source, output, pages)
            else:
                failure = _image(source, output, fmt)
            if failure:
                return failure
            if command_cancelled():
                return cancelled_result()
            if _identity(source) != identity:
                return _failure("target_changed", "The source changed during conversion. Try again.")
            if not output.is_file() or not output.stat().st_size:
                return _failure("output_unverified", "No nonempty output was produced.")
            if fmt == "pdf":
                with output.open("rb") as stream:
                    if stream.read(5) != b"%PDF-":
                        return _failure("output_unverified", "PDF header validation failed.")
            dest = _unique_completed_file(output, source.with_suffix("." + fmt))
        return {"success": True, "status": "file_created", "path": str(dest), "output": str(dest),
                "message": f"Created {fmt.upper()} at {dest}. Check the converted content."}
    except subprocess.TimeoutExpired:
        return _failure("timeout", "Conversion timed out. No final output was published.")
    except (UnidentifiedImageError, Image.DecompressionBombError):
        return _failure("invalid_image", "Choose a supported, readable still image up to 30 megapixels.")
    except (OSError, ValueError, RuntimeError, SyntaxError) as exc:
        logger.warning("[CONVERSION] Failed (%s)", type(exc).__name__)
        return _failure("error", "Conversion failed. Check the file and permissions on its folder.")


CONVERSION_HANDLERS = {"convert_to_" + fmt: partial(_convert, fmt=fmt) for fmt in SOURCES}
convert_to_mp3 = CONVERSION_HANDLERS["convert_to_mp3"]
convert_to_pdf = CONVERSION_HANDLERS["convert_to_pdf"]


def execute_conversion(action: str, target: str) -> Dict:
    handler = CONVERSION_HANDLERS.get(action)
    if handler is None:
        return _failure("unsupported", "Unknown output format. Ask for file conversions.")
    return handler(target)
