import ast
import math
import ntpath
import threading
import struct
from typing import Any, Dict, List, Optional

import requests

import config

try:
    import numpy as np  # type: ignore
except Exception:  # noqa: BLE001
    np = None

from .database import MemoryDB

OLLAMA_BASE = "http://localhost:11434"
EMBED_MODEL = "nomic-embed-text"
_LOCK = threading.Lock()
_DB = MemoryDB()

def _valid_vector(vec):
    if not isinstance(vec, (list, tuple)) or not 1 <= len(vec) <= 8192:
        return False
    try:
        return all(type(n) in (int, float) and math.isfinite(n) and abs(n) <= 3.4e38 for n in vec) and any(vec)
    except OverflowError:
        return False


def get_embedding(text: str) -> Optional[List[float]]:
    """Fetch embedding from local Ollama instance."""
    try:
        response = requests.post(
            f"{OLLAMA_BASE}/api/embeddings",
            json={"model": EMBED_MODEL, "prompt": text},
            timeout=1.0
        )
        response.raise_for_status()
        vec = response.json().get("embedding")
        return vec if _valid_vector(vec) else None
    except Exception:
        return None

def cosine_similarity(v1, v2):
    """Simple cosine similarity for vector comparison."""
    if np is None or not _valid_vector(v1) or not _valid_vector(v2) or len(v1) != len(v2):
        return 0
    v1, v2 = np.asarray(v1, dtype=float), np.asarray(v2, dtype=float)
    return np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2))

# Never create an unlimited number of background requests or threads.
_MAX_EMBEDDING_WORKERS = 8
_EMBEDDING_SLOTS = threading.BoundedSemaphore(_MAX_EMBEDDING_WORKERS)


def _fetch_embedding_in_bg(interaction_id: int, content: str) -> None:
    """Update an already persisted row; never duplicate or lose the transcript."""
    try:
        vec = get_embedding(content)
        if not _valid_vector(vec):
            return
        blob = struct.pack(f"{len(vec)}f", *vec)
        with _LOCK:
            _DB.update_interaction_embedding(interaction_id, blob)
    except (OSError, ValueError, TypeError, struct.error):
        # A failed local embedding must not destroy the saved text.
        pass
    finally:
        _EMBEDDING_SLOTS.release()


def save_interaction(
    user_input: str, steps: List[Dict[str, Any]], result: Dict[str, Any], *, source: str | None = None,
) -> None:
    """Persist user/assistant text in order before requesting optional embeddings.

    SQLite inserts are bounded and synchronous; embeddings are best-effort.
    If all worker slots are busy, retain text without an embedding.
    """
    user_text = str(user_input or "").strip()
    result = result if isinstance(result, dict) else {}
    assistant_text = str(result.get("output") or result.get("message") or "").strip()
    user_context = {"source": source, "steps": steps, "status": result.get("status"), "action": result.get("action")}
    reply_context = {}
    if result.get("message") != assistant_text:
        reply_context["message"] = result.get("message")
    with _LOCK:
        rows = _DB.add_turn(user_text, assistant_text, user_context, reply_context)

    # Only human requests are semantic search candidates. Never embed raw tool output.
    if not user_text or source not in (None, "text", "voice"):
        return
    if not _EMBEDDING_SLOTS.acquire(blocking=False):
        return
    try:
        worker = threading.Thread(
            target=_fetch_embedding_in_bg, args=rows[0], name="memory-embedding", daemon=True,
        )
        worker.start()
    except (OSError, RuntimeError):
        _EMBEDDING_SLOTS.release()


def latest_conversation_turn():
    with _LOCK:
        return _DB.latest_conversation_turn()


def _bounded_limit(limit):
    try:
        return max(1, min(int(limit), 100))
    except (ValueError, TypeError, OverflowError):
        return 5


def get_recent_history(limit: int = 5) -> List[Dict[str, Any]]:
    """Return the last human turns in chronological order."""
    with _LOCK:
        rows = _DB.recent_conversation_turns(_bounded_limit(limit), allow_unlinked=True)

    turns = []
    for row in reversed(rows):
        result = {}
        if row["reply"]:
            result["output"] = row["reply"]
        if row["status"]:
            result["status"] = row["status"]
        turns.append({"user_input": row["request"], "steps": [], "result": result})
    return turns


def _document_reference(raw):
    """Expose a basename and chunk number only. Older indexers wrote Python repr."""
    if not isinstance(raw, str) or len(raw) > 4096:
        return None
    try:
        data = ast.literal_eval(raw) if raw.startswith("{'") else _DB._turn_metadata(raw)
    except (ValueError, TypeError, SyntaxError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    name, index = data.get("filename"), data.get("chunk_index")
    if not isinstance(name, str) or type(index) is not int or index < 0:
        return None
    name = ntpath.basename(name).strip()
    if not name or not name.isprintable():
        return None
    return {"role": "document", "source": name[:160], "chunk_index": index}


def get_relevant_context(user_input: str, limit: int = 3, *, fallback=True) -> List[Dict[str, Any]]:
    """Retrieve positive matches. Past assistant assertions are not independent evidence."""
    limit = _bounded_limit(limit)

    def unavailable():
        return get_recent_history(limit) if fallback else []

    if np is None:
        return unavailable()
    roles = ("user", "knowledge_source") if config.ENABLE_KNOWLEDGE_INDEXER else ("user",)
    with _LOCK:
        entries = _DB.get_all_embeddings(roles=roles)
    if not entries:
        return unavailable()
    query = get_embedding(user_input)
    if not _valid_vector(query):
        return unavailable()
    unit = np.asarray(query, dtype=float)
    unit /= np.linalg.norm(unit)
    scored = []
    valid = False
    for entry in entries:
        blob = entry["embedding"]
        if len(blob) != unit.size * 4:
            continue
        if entry["role"] == "knowledge_source":
            reference = _document_reference(entry["context"])
            if not reference:
                continue
        elif _DB.human_metadata(entry["context"]) is not None:
            reference = {"role": "user", "source": "History"}
        else:
            continue
        vector = np.frombuffer(blob, dtype=np.float32).astype(float)
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm <= 0:
            continue
        valid = True
        score = float(np.dot(unit, vector) / norm)
        if score > 0:
            scored.append((score, {"user_input": entry["content"], "steps": [], "result": {}, **reference}))

    if not valid:
        return unavailable()
    scored.sort(key=lambda item: item[0], reverse=True)
    return [item for _, item in scored[:limit]]


def store_preference(key: str, value: Any) -> None:
    """Store learned preference in SQLite."""
    with _LOCK:
        _DB.upsert_knowledge(key, str(value), category="preference")

def get_preference(key: str) -> Optional[str]:
    """Retrieve learned preference."""
    try:
        with _LOCK:
            return _DB.get_preference(key)
    except Exception:
        return None

# ─── Background Observer Helpers ───────────────────────────

def log_observation(kind: str, target: str, meta: Dict | None = None) -> None:
    """Persist lightweight observation."""
    with _LOCK:
        _DB.log_observation(kind, target, meta)


def record_pattern(sequence: List[str], label: str | None = None) -> dict:
    """Store a pattern with optional embedding to enable semantic grouping."""
    vec = get_embedding(" -> ".join(sequence)) or []
    blob = struct.pack(f'{len(vec)}f', *vec) if vec else None
    with _LOCK:
        return _DB.record_pattern(sequence, label, blob)


def mark_pattern_suggested(sequence: List[str]) -> None:
    with _LOCK:
        _DB.mark_pattern_suggested(sequence)


def top_patterns(min_count: int = 2, limit: int = 5) -> List[dict]:
    with _LOCK:
        return _DB.get_top_patterns(min_count=min_count, limit=limit)


def add_scheduled_task(label: str, command: str, run_at, recur_seconds: int = 0, auto_execute: bool = False,
                       source: str = "user", metadata: Dict | None = None) -> int:
    with _LOCK:
        return _DB.add_scheduled_task(label, command, run_at, recur_seconds, auto_execute, source, metadata)


def due_tasks(now=None) -> List[dict]:
    with _LOCK:
        return _DB.due_tasks(now=now)


def mark_task_run(task_id: int, status: str = "completed") -> None:
    with _LOCK:
        _DB.mark_task_run(task_id, status)
