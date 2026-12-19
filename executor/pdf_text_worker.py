"""Isolated Qt PDF conversion worker. Called only on approved local files."""
from pathlib import Path
import re
import sys


# Page parsing adapted from OpenJarvis tools/pdf_tool.py, Apache-2.0.
# Copyright 2025 The OpenJarvis Authors. See third_party/openjarvis/LICENSE.
# Modified to reject invalid and out-of-document requests instead of clipping.
MAX_PAGES = 300


def parse_pages(pages_str: str, total_pages: int = MAX_PAGES) -> list[int]:
    """Convert 1-based lists and inclusive ranges to unique indices in document order."""
    if not isinstance(pages_str, str) or len(pages_str) > 256 or not 1 <= total_pages <= MAX_PAGES:
        raise ValueError("Invalid PDF page selection")
    result = set()
    for part in pages_str.split(","):
        match = re.fullmatch(r"[ \t]*([0-9]{1,3})(?:[ \t]*-[ \t]*([0-9]{1,3}))?[ \t]*", part)
        if not match:
            raise ValueError("Expected a page number or range")
        start = int(match[1])
        end = int(match[2] or match[1])
        if not 1 <= start <= end <= total_pages:
            raise ValueError("Page range outside the document")
        result.update(range(start - 1, end))
    return sorted(result)


def convert(source, output, pages=None):
    from PySide6.QtGui import QGuiApplication, QPdfWriter, QTextDocument
    from PySide6.QtPdf import QPdfDocument

    app = QGuiApplication([])
    pdf = QPdfDocument(None)
    if output.suffix == ".pdf":
        if source.stat().st_size > 1024 * 1024:
            return 3
        text = source.read_text(encoding="utf-8-sig")
        if not text.strip() or "\0" in text:
            return 4
        doc = QTextDocument()
        doc.setPlainText(text)
        writer = QPdfWriter(str(output))
        doc.print_(writer)
        del writer
        path = output
    else:
        path = source
    if pdf.load(str(path)) != QPdfDocument.Error.None_ or not pdf.pageCount():
        return 2
    if pdf.pageCount() > MAX_PAGES:
        return 3
    if output.suffix == ".txt":
        try:
            selected = range(pdf.pageCount()) if pages is None else parse_pages(pages, pdf.pageCount())
        except ValueError:
            return 5
        size = 0
        found = False
        with output.open("x", encoding="utf-8") as stream:
            for index, page in enumerate(selected):
                text = pdf.getAllText(page).text()
                size += len(text)
                if size > 2_000_000:
                    return 3
                found |= bool(text.strip())
                if index:
                    stream.write("\n\n")
                stream.write(text)
        if not found:
            return 4
    pdf.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(convert(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:]))
