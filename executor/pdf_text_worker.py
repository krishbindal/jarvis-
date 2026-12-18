"""Isolated Qt PDF conversion worker. Called only on approved local files."""
from pathlib import Path
import sys


def convert(source, output):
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
    if pdf.pageCount() > 300:
        return 3
    if output.suffix == ".txt":
        size = 0
        found = False
        with output.open("x", encoding="utf-8") as stream:
            for page in range(pdf.pageCount()):
                text = pdf.getAllText(page).text()
                size += len(text)
                if size > 2_000_000:
                    return 3
                found |= bool(text.strip())
                if page:
                    stream.write("\n\n")
                stream.write(text)
        if not found:
            return 4
    pdf.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(convert(Path(sys.argv[1]), Path(sys.argv[2])))
