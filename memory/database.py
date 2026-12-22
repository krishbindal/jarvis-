import ast
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from core.privacy import redact


class MemoryDB:
    # Caps to prevent unbounded growth
    MAX_INTERACTIONS = 5000
    MAX_OBSERVATIONS = 10000
    PRUNE_DAYS = 30  # Delete usage_stats older than this

    def __init__(self, db_path="memory/jarvis.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._init_db()
        self.prune()  # Cleanup on every startup

    def _init_db(self):
        """Setup SQLite tables."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()

            # Performance: WAL mode for better concurrent read/write from background threads
            cursor.execute("PRAGMA journal_mode=WAL")
            # Reclaim disk space from deleted rows
            cursor.execute("PRAGMA auto_vacuum=INCREMENTAL")
            
            # Interactions Table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS interactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    context TEXT,         -- Store JSON string for current window/process
                    embedding BLOB        -- Store vector embedding (to be used later if local vector db needed)
                )
            ''')
            
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS note_vectors (
                    filename TEXT PRIMARY KEY,
                    digest TEXT NOT NULL,
                    vectors BLOB NOT NULL
                )
            """)

            # Knowledge/Preferences Table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT UNIQUE NOT NULL,
                    value TEXT NOT NULL,
                    category TEXT DEFAULT 'general',
                    updated_at TEXT NOT NULL
                )
            ''')
            
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS dashboard_reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    due REAL NOT NULL,
                    message TEXT NOT NULL,
                    interval_seconds INTEGER NOT NULL DEFAULT 0,
                    paused INTEGER NOT NULL DEFAULT 0
                )
            """)
            # Keep existing one-time reminders on upgrade. Recheck under the
            # write lock if another dashboard is upgrading the same database.
            def reminder_columns():
                return {row[1] for row in cursor.execute("PRAGMA table_info(dashboard_reminders)")}
            if not {"interval_seconds", "paused"} <= reminder_columns():
                cursor.execute("BEGIN IMMEDIATE")
                if "interval_seconds" not in reminder_columns():
                    cursor.execute("ALTER TABLE dashboard_reminders ADD COLUMN interval_seconds INTEGER NOT NULL DEFAULT 0")
                if "paused" not in reminder_columns():
                    cursor.execute("ALTER TABLE dashboard_reminders ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
                conn.commit()

            # Phase 24: Usage Stats for Habit Tracking
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS usage_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
            ''')

            # Phase 30+: Lightweight telemetry for background observer
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    target TEXT NOT NULL,
                    meta TEXT
                )
            ''')

            # Phase 30+: Learned patterns for auto-suggestions
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS patterns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pattern TEXT UNIQUE NOT NULL,
                    label TEXT,
                    count INTEGER DEFAULT 1,
                    last_seen TEXT NOT NULL,
                    last_suggested TEXT,
                    embedding BLOB
                )
            ''')

            # Phase 30+: Scheduler for triggered/recurring tasks
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS scheduled_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    command TEXT NOT NULL,
                    run_at TEXT NOT NULL,
                    recur_seconds INTEGER DEFAULT 0,
                    auto_execute INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'pending',
                    last_run TEXT,
                    source TEXT DEFAULT 'user',
                    metadata TEXT
                )
            ''')
            
            conn.commit()

    def prune(self):
        """Remove old rows to prevent unbounded DB growth."""
        try:
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                cursor = conn.cursor()

                # Cap interactions table
                cursor.execute("SELECT COUNT(*) FROM interactions")
                count = cursor.fetchone()[0]
                if count > self.MAX_INTERACTIONS:
                    excess = count - self.MAX_INTERACTIONS
                    cursor.execute(
                        "DELETE FROM interactions WHERE id IN "
                        "(SELECT id FROM interactions ORDER BY id ASC LIMIT ?)",
                        (excess,),
                    )

                # Cap observations table
                cursor.execute("SELECT COUNT(*) FROM observations")
                count = cursor.fetchone()[0]
                if count > self.MAX_OBSERVATIONS:
                    excess = count - self.MAX_OBSERVATIONS
                    cursor.execute(
                        "DELETE FROM observations WHERE id IN "
                        "(SELECT id FROM observations ORDER BY id ASC LIMIT ?)",
                        (excess,),
                    )

                # Delete old usage_stats
                cutoff = (datetime.now() - timedelta(days=self.PRUNE_DAYS)).isoformat()
                cursor.execute(
                    "DELETE FROM usage_stats WHERE timestamp < ?", (cutoff,)
                )

                conn.commit()

                # Reclaim freed disk space
                cursor.execute("PRAGMA incremental_vacuum")
        except Exception:
            pass  # Never crash the app over pruning

    def add_interaction(self, role, content, context=None, embedding=None):
        """Log a user/ai interaction with optional vector embedding."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO interactions (timestamp, role, content, context, embedding) VALUES (?, ?, ?, ?, ?)",
                (datetime.now().isoformat(), role, content, str(context) if context else None, embedding)
            )
            conn.commit()
            return cursor.lastrowid

    def add_turn(self, user_text, assistant_text, user_context, assistant_context):
        """Commit both sides together so readers cannot pair half-written turns."""
        rows = []
        statement = "INSERT INTO interactions (timestamp, role, content, context) VALUES (?, ?, ?, ?)"
        stamp = datetime.now().isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            user_id = None
            if user_text:
                user_id = conn.execute(statement, (
                    stamp, "user", user_text, json.dumps(user_context, default=str),
                )).lastrowid
                rows.append((user_id, user_text))
            if assistant_text:
                context = {**assistant_context, "reply_to": user_id}
                reply_id = conn.execute(statement, (
                    stamp, "assistant", assistant_text, json.dumps(context, default=str),
                )).lastrowid
                rows.append((reply_id, assistant_text))
        return rows

    def latest_conversation_turn(self):
        """Read the last human request and its recorded reply in one SQLite snapshot.

        Older rows have no input source. Return them as unattributed history.
        Never use an indexed document or a new autonomous task as a human turn.
        """
        turns = self.recent_conversation_turns(1)
        return turns[0] if turns else None

    def recent_conversation_turns(self, limit, *, allow_unlinked=False):
        """Read newest first in one snapshot. Only human requests consume the budget."""
        turns = []
        following = None
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, role, content, context FROM interactions "
                "WHERE role IN ('user', 'assistant') ORDER BY id DESC"
            )
            for row in rows:
                reply, following = following, row
                if row["role"] != "user":
                    continue
                metadata = self.human_metadata(row["context"])
                if metadata is None:
                    continue
                status = metadata.get("status")
                turn = {"request": row["content"], "reply": None,
                        "source": metadata.get("source"), "action": metadata.get("action"),
                        "status": status if isinstance(status, str) and status else None}
                if reply is not None and reply["role"] == "assistant":
                    evidence = self._turn_metadata(reply["context"])
                    linked = evidence.get("reply_to")
                    matches = type(linked) is int and linked == row["id"]
                    if "source" not in metadata and "reply_to" not in evidence:
                        # Legacy writers used this exact repr. Bare adjacent rows
                        # may inform chat context only, never explicit recall.
                        matches = reply["context"] == str({"original_query": row["content"]})
                        if allow_unlinked and row["context"] is None and reply["context"] is None:
                            matches = True
                    if matches:
                        message = evidence.get("message")
                        turn["reply"] = message if isinstance(message, str) and message else reply["content"]
                turns.append(turn)
                if len(turns) >= limit:
                    break
        return turns

    @classmethod
    def human_metadata(cls, raw):
        metadata = cls._turn_metadata(raw)
        if metadata.get("source") not in (None, "voice", "text"):
            return None
        if not metadata and raw and raw != "{}":
            # The legacy writer stored a single steps key. Reject malformed or
            # mixed-source records rather than attributing them to a human.
            if not isinstance(raw, str) or len(raw) > 4096 or not raw.startswith("{'steps': "):
                return None
            try:
                old = ast.literal_eval(raw)
            except (ValueError, TypeError, SyntaxError, RecursionError):
                return None
            if not isinstance(old, dict) or old.keys() != {"steps"} or not isinstance(old["steps"], list):
                return None
        return metadata

    @staticmethod
    def _turn_metadata(raw):
        # Previous versions stored Python repr strings. Those rows can supply
        # transcript text but cannot establish a structured execution status.
        try:
            value = json.loads(raw) if raw else {}
        except (ValueError, TypeError, RecursionError):
            return {}
        return value if isinstance(value, dict) else {}

    def update_interaction_embedding(self, interaction_id: int, embedding: bytes) -> None:
        """Attach an embedding to an existing interaction without duplicating text."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                "UPDATE interactions SET embedding = ? WHERE id = ?",
                (embedding, interaction_id),
            )

    def get_recent_history(self, limit=10):
        """Fetch the last N interactions as dicts."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT role, content, context FROM interactions ORDER BY id DESC LIMIT ?", (limit,)
            )
            rows = cursor.fetchall()[::-1]
            return [{"role": row["role"], "content": row["content"], "context": row["context"]} for row in rows]

    def get_all_embeddings(self, limit=500, *, roles=("user", "assistant", "knowledge_source")):
        """Fetch recent stored embeddings for vector search (capped to prevent RAM bloat)."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            slots = ",".join("?" for _ in roles)
            rows = conn.execute(
                "SELECT role, content, context, embedding FROM interactions "
                f"WHERE role IN ({slots}) AND typeof(embedding)='blob' "
                "AND length(embedding) BETWEEN 4 AND 32768 ORDER BY id DESC LIMIT ?",
                (*roles, limit),
            )
            return [dict(row) for row in rows]

    def note_vectors(self, name, digest):
        """Bound reads to 132 chunks of at most 8192 float32 coordinates each."""
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT vectors FROM note_vectors WHERE filename=? AND digest=? "
                "AND typeof(vectors)='blob' AND length(vectors) BETWEEN 4 AND 4325376",
                (name, digest),
            ).fetchone()
            return row[0] if row else None

    def save_note_vectors(self, name, digest, vectors):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO note_vectors VALUES (?, ?, ?)", (name, digest, vectors))

    def prune_note_vectors(self, names):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            obsolete = [(name,) for name, in conn.execute("SELECT filename FROM note_vectors") if name not in names]
            conn.executemany("DELETE FROM note_vectors WHERE filename=?", obsolete)

    def get_preference(self, key):
        """Retrieve a learned preference by key."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM knowledge WHERE key = ? AND category='preference'", (key,))
            res = cursor.fetchone()
            return res[0] if res else None

    def upsert_knowledge(self, key, value, category='general'):
        """Store or update a learned preference/fact without touching approved local items."""
        if category == "local_memory" or key.casefold().startswith("local:"):
            raise ValueError("Local memories require explicit approval.")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO knowledge (key, value, category, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at WHERE knowledge.category=excluded.category
            ''', (key, value, category, datetime.now().isoformat()))
            conn.commit()
    def log_usage(self, action, target):
        """Track app/url usage for habit prediction."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO usage_stats (action, target, timestamp) VALUES (?, ?, ?)",
                (action, redact(target), datetime.now().isoformat())
            )
            conn.commit()

    def get_top_habits(self, limit=5):
        """Find most frequent actions."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('''
                SELECT action, target, COUNT(*) as count 
                FROM usage_stats 
                GROUP BY action, target 
                ORDER BY count DESC 
                LIMIT ?
            ''', (limit,))
            return [dict(row) for row in cursor.fetchall()]

    # ─── Observations & Patterns ─────────────────────────────

    def log_observation(self, kind: str, target: str, meta: dict | None = None) -> None:
        """Persist lightweight telemetry from the background observer."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO observations (timestamp, kind, target, meta) VALUES (?, ?, ?, ?)",
                (datetime.now().isoformat(), kind, target, json.dumps(meta or {})),
            )
            conn.commit()

    def record_pattern(self, sequence: list[str], label: str | None = None, embedding: bytes | None = None) -> dict:
        """
        Upsert a pattern occurrence.
        Returns the updated row (count, label, last_seen).
        """
        pattern_key = json.dumps(sequence)
        now = datetime.now().isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                '''
                INSERT INTO patterns (pattern, label, count, last_seen, embedding)
                VALUES (?, ?, 1, ?, ?)
                ON CONFLICT(pattern) DO UPDATE SET
                    count = patterns.count + 1,
                    label = COALESCE(?, patterns.label),
                    last_seen = excluded.last_seen
                ''',
                (pattern_key, label, now, embedding, label),
            )
            cursor.execute("SELECT pattern, label, count, last_seen, last_suggested FROM patterns WHERE pattern = ?", (pattern_key,))
            row = cursor.fetchone()
            return dict(row) if row else {}

    def mark_pattern_suggested(self, sequence: list[str]) -> None:
        pattern_key = json.dumps(sequence)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE patterns SET last_suggested = ? WHERE pattern = ?",
                (datetime.now().isoformat(), pattern_key),
            )
            conn.commit()

    def get_top_patterns(self, min_count: int = 2, limit: int = 5) -> list[dict]:
        """Return frequent patterns for reporting/suggestions."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                '''
                SELECT pattern, label, count, last_seen, last_suggested
                FROM patterns
                WHERE count >= ?
                ORDER BY count DESC, last_seen DESC
                LIMIT ?
                ''',
                (min_count, limit),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ─── Scheduler ───────────────────────────────────────────

    def add_scheduled_task(self, label: str, command: str, run_at: datetime, recur_seconds: int = 0,
                           auto_execute: bool = False, source: str = "user", metadata: dict | None = None) -> int:
        """Insert a scheduled or recurring task; returns task ID."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute(
                '''
                INSERT INTO scheduled_tasks (label, command, run_at, recur_seconds, auto_execute, status, source, metadata)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
                ''',
                (label, command, run_at.isoformat(), recur_seconds, 1 if auto_execute else 0, source, json.dumps(metadata or {})),
            )
            conn.commit()
            return cursor.lastrowid

    def due_tasks(self, now: datetime | None = None) -> list[dict]:
        """Return pending or recurring tasks that should run at the provided time."""
        ts = now or datetime.now()
        due: list[dict] = []
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM scheduled_tasks WHERE status IN ('pending', 'recurring')"
            )
            rows = cursor.fetchall()
            for row in rows:
                run_at = datetime.fromisoformat(row["run_at"])
                recur = row["recur_seconds"] or 0
                last_run = datetime.fromisoformat(row["last_run"]) if row["last_run"] else None

                next_run = run_at
                if recur and last_run:
                    next_run = last_run + timedelta(seconds=recur)

                if next_run <= ts:
                    rec = dict(row)
                    rec["next_run"] = next_run
                    rec["auto_execute"] = bool(rec.get("auto_execute"))
                    rec["recur_seconds"] = recur
                    due.append(rec)
        return due

    def mark_task_run(self, task_id: int, status: str = "completed") -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cursor = conn.cursor()
            cursor.execute(
                '''
                UPDATE scheduled_tasks
                SET last_run = ?, status = ?
                WHERE id = ?
                ''',
                (datetime.now().isoformat(), status, task_id),
            )
            conn.commit()

# Single-use migration helper from JSON
if __name__ == "__main__":
    db = MemoryDB()
    print("Memory database initialized.")
