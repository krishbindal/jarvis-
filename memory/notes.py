"""Read-only, explicitly requested search over a bounded local notes folder."""
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat

import config
from core.file_policy import is_sensitive_file
from core.privacy import redact
from core.command_control import command_cancelled

MAX_BYTES = 64 * 1024
MAX_FILES = 64
CHUNK_SIZE = 500


def notes_query(text):
    match = re.fullmatch(r"(?:please\s+)?search my notes(?: for)?(?:\s+(.+))?", text.strip(), re.I | re.S)
    if not match:
        return None
    return (match[1] or "").strip().rstrip("?!")


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def note_paths():
    root = Path(config.KNOWLEDGE_DIR).expanduser()
    info = root.lstat()
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError("Expected a local notes directory")
    paths = []
    for path in root.iterdir():
        if (path.suffix.lower() in {".md", ".txt"} and not path.name.startswith(".")
                and path.name.isprintable() and len(path.name) <= 160 and not is_sensitive_file(path)):
            paths.append(path)
            if len(paths) > MAX_FILES:
                raise ValueError("Too many notes")
    return sorted(paths)


def read_note(path):
    """Reject links, special files and files replaced during open."""
    try:
        if is_sensitive_file(path):
            return None
        info = path.lstat()
        hidden = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN
        if hidden or _linked(info) or info.st_nlink != 1 or not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return None
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return None
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or b"\x00" in raw:
            return None
        text = raw.decode("utf-8-sig")
        if not text.strip():
            return None
        # Version the digest when filtering changes so old embeddings cannot
        # be mistaken for vectors of redacted passages.
        clean = redact(text)
        return hashlib.sha256(clean.encode("utf-8")).hexdigest(), clean
    except (OSError, UnicodeError):
        return None


def chunks(text):
    return [text[i:i+CHUNK_SIZE] for i in range(0, len(text), CHUNK_SIZE)]


def _related(notes, query):
    """Use only vectors for the current file digest and exact chunk layout."""
    from memory import memory_store as store
    np = store.np
    if np is None or not notes:
        return []
    query_vec = None
    matches = []
    for path, (digest, text) in notes.items():
        if command_cancelled():
            return []
        parts = chunks(text)
        packed = store._DB.note_vectors(path.name, digest)
        if not packed:
            continue
        if query_vec is None:
            vector = store.get_embedding(query)
            if not store._valid_vector(vector):
                break
            query_vec = np.asarray(vector, dtype=float)
            query_vec /= np.linalg.norm(query_vec)
        if len(packed) != len(parts) * query_vec.size * 4:
            continue
        rows = np.frombuffer(packed, dtype=np.float32).reshape(len(parts), -1).astype(float)
        for index, row in enumerate(rows):
            norm = np.linalg.norm(row)
            if not np.isfinite(norm) or norm <= 0:
                continue
            score = float(np.dot(query_vec, row) / norm)
            if score >= 0.65:
                matches.append((score, path, index * CHUNK_SIZE, parts[index]))
    return sorted(matches, key=lambda item: item[0], reverse=True)


def _literal(notes, query):
    matches = []
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    for path, (_, text) in notes.items():
        match = pattern.search(text)
        if match:
            start = max(0, match.start() - 100)
            matches.append((1, path, start, text[start:start+CHUNK_SIZE]))
    return matches


def search_notes(query, alternatives=()):
    def failure(message, status="notes_unavailable"):
        return {"status": status, "success": False, "message": message}

    if not config.ENABLE_KNOWLEDGE_INDEXER:
        return failure("Local note search is off. Enable JARVIS_ENABLE_KNOWLEDGE_INDEXER to use it.")
    if not query or len(query) > 256 or not query.isprintable():
        return failure("Enter a single search phrase of up to 256 characters.", "clarification_required")
    try:
        paths = note_paths()
    except ValueError:
        return failure(f"The notes folder exceeds the {MAX_FILES} file limit.")
    except (OSError, RuntimeError):
        return failure("The configured notes folder is unavailable. Check JARVIS_KNOWLEDGE_DIR.")

    notes = {}
    for path in paths:
        if command_cancelled():
            return failure("Note search cancelled.", "cancelled")
        snapshot = read_note(path)
        if snapshot is None:
            continue
        notes[path] = snapshot
    matches = _literal(notes, query)
    heading = "Literal matches"
    if not matches and isinstance(alternatives, (list, tuple)):
        for phrase in alternatives[:3]:
            if not isinstance(phrase, str) or not phrase.strip() or len(phrase) > 256 or not phrase.isprintable():
                continue
            matches = _literal(notes, phrase)
            if matches:
                heading = f'No literal match for “{query}”. Matched alternate voice transcript “{phrase}”.'
                break
    if not matches:
        heading = "Possibly related excerpts (no literal match)"
        try:
            matches = _related(notes, query)
        except sqlite3.Error:
            return failure("No literal match. The optional similarity index is unavailable.")
    results = []
    for _, path, offset, excerpt in matches[:3]:
        if command_cancelled():
            return failure("Note search cancelled.", "cancelled")
        if read_note(path) != notes[path]:
            continue
        line = notes[path][1].count("\n", 0, offset) + 1
        results.append(f"{path.name} (from line {line})\n{excerpt}")
    if not results:
        return failure(f"No verified match in {len(notes)} readable notes.", "notes_no_match")
    return {"status": "notes_found", "success": True, "message": heading + "\n\n" + "\n\n".join(results)}
