"""One-time, display-only tasks inspired by OpenJarvis scheduler/scheduler.py."""
from contextlib import closing
from datetime import datetime
import json
import re
import sqlite3
import time

from core.action_policy import ApprovalPreview, check_action
from core.command_control import cancelled_result, command_cancelled
from core.privacy import redact
from memory import personality

_HELP = "Try Save reminder in 10 minutes to take a break, List saved reminders or Cancel saved reminder 1."
_SELECT = "SELECT id, due, message FROM dashboard_reminders"
_LIMIT = 32


def parse(text):
    if text.casefold().rstrip(".!?") == "list saved reminders":
        return ("list",)
    if re.match(r"cancel saved reminder\b", text, re.I):
        match = re.fullmatch(r"cancel saved reminder (\d{1,18})[.!]?", text, re.I)
        return ("cancel", int(match[1])) if match else ("help",)
    if re.match(r"save (?:a )?reminder\b", text, re.I):
        match = re.fullmatch(r"save (?:a )?reminder in (\d{1,7}) (seconds?|minutes?|hours?|days?) to (.+)", text, re.I)
        if match:
            seconds = int(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2][0].lower()]
            message = match[3].strip()
            if 1 <= seconds <= 604800 and 0 < len(message) <= 300 and message.isprintable() and redact(message) == message:
                return "create", seconds, message
        return ("help",)
    return None


def _label(row):
    key, due, message = row
    stamp = datetime.fromtimestamp(due).astimezone().isoformat(timespec="seconds")
    return f"#{key} • {stamp} • {redact(message)}"


def _result(status, message, success=False):
    return {"status": status, "message": message, "success": success}


def manage(request):
    op = request[0]
    if op == "help":
        return _result("invalid_reminder", _HELP)
    try:
        with closing(sqlite3.connect(personality.DB_PATH, timeout=1)) as db:
            if op == "list":
                rows = db.execute(_SELECT + " ORDER BY due, id LIMIT ?", (_LIMIT,)).fetchall()
                return _result("saved_reminders", "\n".join(map(_label, rows)) or "No saved reminders.", True)
            if op == "cancel":
                row = db.execute(_SELECT + " WHERE id=?", (request[1],)).fetchone()
                if not row:
                    return _result("reminder_missing", "No matching saved reminder.")
                preview = ApprovalPreview("Delete this saved reminder?", _label(row))
            elif op == "create":
                _, seconds, message = request
                preview = ApprovalPreview(
                    f"Save locally and display in {seconds} seconds or when the dashboard next opens?",
                    json.dumps({"message": message, "delay_seconds": seconds}, ensure_ascii=False))
            else:
                return _result("invalid_reminder", _HELP)
            denied = check_action("manage_reminder", preview)
            if denied is not None:
                return denied
            with db:
                db.execute("BEGIN IMMEDIATE")
                if command_cancelled():
                    return cancelled_result()
                if op == "cancel":
                    if not db.execute("DELETE FROM dashboard_reminders WHERE id=? AND due=? AND message=?", row).rowcount:
                        return _result("target_changed", "Reminder already delivered, removed or changed.")
                    return _result("reminder_cancelled", f"Cancelled saved reminder #{row[0]}.", True)
                if db.execute("SELECT COUNT(*) FROM dashboard_reminders").fetchone()[0] >= _LIMIT:
                    return _result("capacity_reached", "Cancel a reminder before saving more than 32.")
                due = time.time() + seconds
                key = db.execute("INSERT INTO dashboard_reminders(due,message) VALUES(?,?)", (due, message)).lastrowid
                return _result("reminder_saved", f"Saved dashboard reminder #{key}. It will appear when JARVIS is open.", True)
    except (sqlite3.Error, ValueError, OverflowError, OSError):
        return _result("unavailable", "Could not access saved reminders.")


def claim_due():
    """Claim once across windows. No write lock while waiting for the next deadline."""
    with closing(sqlite3.connect(personality.DB_PATH, timeout=0)) as db, db:
        now = time.time()
        rows = db.execute(_SELECT + " ORDER BY due, id LIMIT ?", (_LIMIT,)).fetchall()
        ready = []
        for row in rows:
            if row[1] > now:
                return ready, min(60, row[1] - now)
            label = _label(row)
            if db.execute("DELETE FROM dashboard_reminders WHERE id=? AND due=? AND message=?", row).rowcount:
                ready.append(label)
        return ready, None
