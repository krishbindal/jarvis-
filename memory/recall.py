"""Read-only recall of the latest saved conversation turn."""
import re
import sqlite3

from memory import memory_store


_PATTERNS = {
    "request": re.compile(
        r"what did i (?:just |last )?(?:ask(?: you(?: to do)?)?|say(?: to you)?)"
        r"|what (?:was|is) my (?:last|previous) (?:command|request|message)"
        r"|show (?:me )?my last (?:command|request|message)"
    ),
    "reply": re.compile(
        r"what did you (?:just |last )?(?:say|reply|tell me)"
        r"|what (?:was|is) your (?:last|previous) (?:reply|response|answer)"
        r"|show (?:me )?your last (?:reply|response|answer)"
    ),
    "outcome": re.compile(
        r"what happened to my (?:last|previous) (?:command|request)"
        r"|did my (?:last|previous) (?:command|request) (?:succeed|work)"
    ),
}


def recall_subject(text: str) -> str | None:
    words = " ".join(text.casefold().strip().rstrip("?.!").split()).removeprefix("please ")
    for subject, pattern in _PATTERNS.items():
        if pattern.fullmatch(words):
            return subject
    return None


def recall_turn(subject: str) -> dict:
    try:
        turn = memory_store.latest_conversation_turn()
    except sqlite3.Error:
        return {"status": "memory_unavailable", "success": False,
                "message": "I could not read the local conversation history."}
    if turn is None:
        return {"status": "memory_empty", "success": False,
                "message": "There is no earlier request in the local conversation history."}

    if subject == "request":
        message = f'The last recorded request was “{turn["request"]}”.'
    elif subject == "reply" and turn["reply"]:
        message = f'The recorded reply was “{turn["reply"]}”.'
    elif subject == "outcome" and turn["status"]:
        message = f'The recorded status was {turn["status"]}.'
        if turn["reply"]:
            message += f' The reply was “{turn["reply"]}”.'
    else:
        detail = "reply" if subject == "reply" else "execution status"
        return {"status": "memory_incomplete", "success": False,
                "message": f"The last request has no recorded {detail}."}
    return {"status": "memory_recalled", "success": True, "message": message}
