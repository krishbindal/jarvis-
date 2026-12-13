"""Build optional local similarity vectors without copying document text into chat history."""
import sqlite3
import struct
import threading

import config
from memory import memory_store as store
from memory.notes import chunks, note_paths, read_note
from utils.logger import get_logger

logger = get_logger(__name__)


class KnowledgeIndexer:
    def __init__(self, interval_min: int = 60, event_bus=None):
        self._interval = max(1, interval_min) * 60
        self._stop = threading.Event()
        self._thread = None
        if event_bus:
            event_bus.subscribe("system_shutdown", self.stop)

    def start(self):
        if not config.ENABLE_KNOWLEDGE_INDEXER or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._indexer_loop, daemon=True, name="KnowledgeIndexer")
        self._thread.start()

    def stop(self, *_args):
        self._stop.set()

    def _index_once(self):
        paths = note_paths()
        names = {path.name for path in paths}
        store._DB.prune_note_vectors(names)
        for path in paths:
            if self._stop.is_set():
                return
            snapshot = read_note(path)
            if snapshot is None:
                continue
            digest, text = snapshot
            if store._DB.note_vectors(path.name, digest):
                continue
            packed = bytearray()
            width = None
            for part in chunks(text):
                if self._stop.is_set():
                    return
                vector = store.get_embedding(part)
                if not store._valid_vector(vector) or (width is not None and len(vector) != width):
                    # Retry next pass. Never commit an incomplete set of vectors.
                    return
                width = len(vector)
                packed.extend(struct.pack(f"{width}f", *vector))
            if not self._stop.is_set() and read_note(path) == snapshot:
                store._DB.save_note_vectors(path.name, digest, bytes(packed))

    def _indexer_loop(self):
        while not self._stop.is_set():
            try:
                self._index_once()
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                logger.warning("Local similarity indexing unavailable (%s)", type(exc).__name__)
            self._stop.wait(self._interval)
