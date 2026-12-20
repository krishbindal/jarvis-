"""Local memory operations based on OpenJarvis memory_manage and user_profile_manage.

Use exact SQLite keys, separate local-only items from planner preferences and
recheck the approved record before any write. No model receives these commands.
"""
from contextlib import closing
import json
import re
import sqlite3

from core.action_policy import ApprovalPreview, check_action
from core.command_control import cancelled_result, command_cancelled
from core.conversation import question_body
from core.privacy import redact
from core.prompt_evidence import suspicious
from memory import personality

_HELP = "Try Remember project: Atlas, Recall memory project, List memories or Forget memory project."
_SECRET = re.compile(r"\b(?:password|passcode|secret|token|api[ _-]?key|private key|pin|otp)\b", re.I)


def parse_memory(text):
    body = question_body(text)
    words = body.casefold().rstrip(".!?")
    if words in {"list memories", "show my memories", "list saved memories"}:
        return "list", "", ""
    if words in {"show my preferences", "list preferences"}:
        return "preferences", "", ""
    if words in {"what is my name", "what's my name"}:
        return "preference", "user_name", ""
    if re.match(r"^remember\b", body, re.I):
        match = re.fullmatch(r"remember\s+(?:that\s+)?(.+?)(?::|\s+is\s+)(.+)", body, re.I)
        if match:
            return "save", match[1].strip().casefold(), match[2].strip()
        return "help", "", ""
    match = re.fullmatch(r"(recall memory|recall preference|forget memory|forget preference)\b(.*)", body, re.I)
    if match:
        op = {"recall memory": "read", "recall preference": "preference", "forget memory": "remove", "forget preference": "remove_pref"}
        return op[match[1].casefold()], match[2].strip().casefold().rstrip(".!?"), ""
    return None


def _result(status, message, ok=False):
    return {"success": ok, "status": status, "message": message}


def manage_memory(request):
    op, label, value = request
    profile = op in {"preferences", "preference", "remove_pref"}
    category = "preference" if profile else "local_memory"
    prefix = "" if profile else "local:"
    if op not in {"list", "preferences"}:
        if not re.fullmatch(r"[\w][\w -]{0,47}", label) or op == "help":
            return _result("invalid_memory", _HELP)
        if op == "save" and (not value or len(value) > 500 or not value.isprintable()):
            return _result("invalid_memory", "Use one printable line of up to 500 characters.")
        raw = label + "=" + value
        if redact(raw) != raw or _SECRET.search(raw) or suspicious(raw):
            return _result("withheld", "Remove secrets or embedded instructions from the memory request.")
    if command_cancelled():
        return cancelled_result()
    key = prefix + label
    try:
        with closing(personality._get_conn()) as db:
            if op in {"list", "preferences"}:
                rows = db.execute("SELECT key FROM knowledge WHERE category=? ORDER BY key LIMIT 51",
                                  (category,)).fetchall()
                labels = [redact(row[0].removeprefix(prefix)) for row in rows[:50]]
                heading = "Preference keys" if profile else "Local memory keys"
                return _result("memory_list", heading + " — " + (", ".join(labels) or "none")
                               + (" (first 50)" if len(rows) > 50 else ""), True)
            sql = "SELECT id, value, updated_at FROM knowledge WHERE key=? AND category=?"
            before = db.execute(sql, (key, category)).fetchone()
            if before is None and op != "save":
                return _result("memory_missing", "No matching saved entry.")
            if op in {"read", "preference"}:
                return _result("memory_found", label + " — " + redact(before[1])[:500], True)
            if op not in {"save", "remove", "remove_pref"}:
                return _result("invalid_memory", _HELP)
            operation = ("Replace" if before else "Save") if op == "save" else "Forget"
            details = {"key": label, "store": category}
            if before:
                details["previous"] = redact(before[1])
            if op == "save":
                details["new"] = value
            preview = ApprovalPreview(f"{operation} {category.replace('_', ' ')} entry “{label}”?",
                                      json.dumps(details, indent=2, ensure_ascii=False))
            denied = check_action("manage_memory", preview)
            if denied is not None:
                return denied
            db.execute("BEGIN IMMEDIATE")
            with db:
                if command_cancelled():
                    return cancelled_result()
                if db.execute(sql, (key, category)).fetchone() != before:
                    return _result("target_changed", "The saved entry changed during approval. Review it again.")
                if op != "save":
                    db.execute("DELETE FROM knowledge WHERE key=? AND category=?", (key, category))
                    return _result("memory_removed", "Removed that entry. Earlier conversations are unchanged.", True)
                if before:
                    db.execute("UPDATE knowledge SET value=?, updated_at=datetime('now') WHERE id=?", (value, before[0]))
                else:
                    db.execute("INSERT INTO knowledge(key,value,category,updated_at) VALUES (?,?,?,datetime('now'))",
                               (key, value, category))
                return _result("memory_saved", "Saved locally. Use Recall memory " + label + " to view it.", True)
    except (sqlite3.Error, OSError):
        return _result("memory_unavailable", "Could not access local memory. Check the database and try again.")
