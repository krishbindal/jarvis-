"""Optional, locally approved Word conversion through Microsoft Word."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile

from core.command_control import cancelled_result, command_cancelled
from executor.system_executor import _confirm_file, _mutation_path


def convert_word_to_pdf(docx_path: str) -> dict:
    """Convert an allowed DOCX to a new verified PDF without replacing files."""
    try:
        source = _mutation_path(docx_path)
        if source.suffix.casefold() != ".docx" or not source.is_file():
            return {"success": False, "status": "invalid_source", "message": "Choose an existing DOCX file."}
        target = source.with_suffix(".pdf")
        if target.exists() or target.is_symlink():
            return {"success": False, "status": "exists", "message": "A destination is already present."}
        denied = _confirm_file("convert_to_pdf", {"Open in Microsoft Word": source, "Save as": target},
                               source=source, destination=target)
        if denied is not None:
            return denied
        from docx2pdf import convert
        if command_cancelled():
            return cancelled_result()
        with tempfile.TemporaryDirectory(prefix=".jarvis-word-", dir=source.parent) as temp:
            staged = Path(temp) / "converted.pdf"
            convert(str(source), str(staged), keep_active=True)
            if command_cancelled():
                return cancelled_result()
            if staged.is_symlink() or not staged.is_file():
                return {"success": False, "status": "unverified", "message": "No new PDF was produced."}
            with staged.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    return {"success": False, "status": "unverified", "message": "Invalid PDF signature."}
            if source.parent.resolve() != source.parent:
                return {"success": False, "status": "target_changed", "message": "The destination folder changed."}
            os.link(staged, target)
        return {"success": True, "status": "file_created", "message": "Created a PDF with a verified header.",
                "pdf_path": str(target), "path": str(target), "output": str(target)}
    except FileExistsError:
        return {"success": False, "status": "exists", "message": "The destination already exists."}
    except (ImportError, NotImplementedError):
        return {"success": False, "status": "unavailable", "message": "Word conversion needs docx2pdf and Microsoft Word."}
    except (Exception, SystemExit):
        # docx2pdf can exit its caller on a backend failure.
        return {"success": False, "status": "conversion_failed", "message": "Word conversion could not be verified."}
