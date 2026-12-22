"""One-time and repeating display-only tasks inspired by OpenJarvis scheduler/scheduler.py."""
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

_HELP = "Try Save reminder every 10 minutes to stretch or List saved reminders. Repeat every 1 minute to 7 days."
_SELECT = "SELECT id, due, message, interval_seconds, paused FROM dashboard_reminders"
_MATCH = " WHERE id=? AND due=? AND message=? AND interval_seconds=? AND paused=?"
_LIMIT = 32


def parse(text):
    if text.casefold().rstrip(".!?") == "list saved reminders":
        return ("list",)
    if re.match(r"(?:cancel|pause|resume) saved reminder\b", text, re.I):
        match = re.fullmatch(r"(cancel|pause|resume) saved reminder #?(\d{1,18})[.!]?", text, re.I)
        return (match[1].lower(), int(match[2])) if match else ("help",)
    if re.match(r"save (?:a )?reminder\b", text, re.I):
        match = re.fullmatch(r"save (?:a )?reminder (in|every) (\d{1,7}) (seconds?|minutes?|hours?|days?) to (.+)", text, re.I)
        if match:
            repeat = match[1].lower() == "every"
            seconds = int(match[2]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[3][0].lower()]
            message = match[4].strip()
            if ((60 if repeat else 1) <= seconds <= 604800 and 0 < len(message) <= 300
                    and message.isprintable() and redact(message) == message):
                return "create", seconds, message, repeat
        return ("help",)
    return None


def _label(row):
    key, due, message, interval, paused = row
    stamp = datetime.fromtimestamp(due).astimezone().isoformat(timespec="seconds")
    timing = "paused" if paused else stamp
    if interval:
        timing += f" • every {interval}s"
    return f"#{key} • {timing} • {redact(message)}"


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
            if op in {"cancel", "pause", "resume"}:
                row = db.execute(_SELECT + " WHERE id=?", (request[1],)).fetchone()
                if not row:
                    return _result("reminder_missing", "No matching saved reminder.")
                if op != "cancel" and not row[3]:
                    return _result("invalid_reminder", "Only repeating reminders support pause and resume.")
                if (op == "pause" and row[4]) or (op == "resume" and not row[4]):
                    return _result("unchanged", "This reminder is already in the requested state.")
                summary = {"cancel": "Delete this saved reminder?", "pause": "Pause this repeating reminder?",
                           "resume": "Resume this reminder after one full interval?"}
                preview = ApprovalPreview(summary[op], _label(row))
            elif op == "create":
                _, seconds, message, repeat = request
                timing = f"every {seconds} seconds until cancelled" if repeat else f"in {seconds} seconds"
                preview = ApprovalPreview(
                    f"Save locally and display {timing} when the dashboard is visible?",
                    json.dumps({"message": message, "delay_seconds": seconds, "repeat": repeat}, ensure_ascii=False))
            else:
                return _result("invalid_reminder", _HELP)
            denied = check_action("manage_reminder", preview)
            if denied is not None:
                return denied
            with db:
                db.execute("BEGIN IMMEDIATE")
                if command_cancelled():
                    return cancelled_result()
                if op != "create":
                    if op == "cancel":
                        change = db.execute("DELETE FROM dashboard_reminders" + _MATCH, row)
                    else:
                        due = time.time() + row[3] if op == "resume" else row[1]
                        change = db.execute("UPDATE dashboard_reminders SET paused=?, due=?" + _MATCH,
                                            (int(op == "pause"), due, *row))
                    if not change.rowcount:
                        return _result("target_changed", "Reminder already delivered, removed or changed.")
                    verb = {"cancel": "cancelled", "pause": "paused", "resume": "resumed"}[op]
                    return _result("reminder_" + verb, f"{verb.title()} saved reminder #{row[0]}.", True)
                if db.execute("SELECT COUNT(*) FROM dashboard_reminders").fetchone()[0] >= _LIMIT:
                    return _result("capacity_reached", "Cancel a reminder before saving more than 32.")
                due = time.time() + seconds
                key = db.execute("INSERT INTO dashboard_reminders(due,message,interval_seconds) VALUES(?,?,?)",
                                 (due, message, seconds if repeat else 0)).lastrowid
                return _result("reminder_saved", f"Saved dashboard reminder #{key}. It will appear when JARVIS is open.", True)
    except (sqlite3.Error, ValueError, OverflowError, OSError):
        return _result("unavailable", "Could not access saved reminders.")


def claim_due():
    """Claim once across windows. No write lock while waiting for the next deadline."""
    with closing(sqlite3.connect(personality.DB_PATH, timeout=0)) as db, db:
        now = time.time()
        rows = db.execute(_SELECT + " WHERE paused=0 AND due<=? ORDER BY due, id LIMIT ?", (now, _LIMIT)).fetchall()
        ready = []
        for row in rows:
            interval = row[3]
            label = _label(row)
            if interval:
                if type(interval) is not int or not 60 <= interval <= 604800:
                    continue
                # Skip missed periods in constant time and preserve the original cadence.
                next_due = row[1] + ((now - row[1]) // interval + 1) * interval
                claim = db.execute("UPDATE dashboard_reminders SET due=?" + _MATCH, (next_due, *row))
            else:
                claim = db.execute("DELETE FROM dashboard_reminders" + _MATCH, row)
            if claim.rowcount:
                ready.append(label)
        next_due = db.execute("SELECT MIN(due) FROM dashboard_reminders WHERE paused=0").fetchone()[0]
        return ready, None if next_due is None else max(0.1, min(60, next_due - now))
