from __future__ import annotations

"""
Universal Dynamic Command Router for JARVIS-X Dexter Copilot.

Architecture (Phase 14 — Clean Separation):
    command_parser.py  => NLP normalization, multi-step split, session context
    command_cache.py   => LRU cache for repeated commands
    command_router.py  => Pattern matching + dynamic type detection (this file)
    action_registry.py => Execution engine with self-healing fallback

Resolve explicit app and website aliases before consulting a planner.
"""

import re
from pathlib import Path, PureWindowsPath
from typing import Dict, List, Optional

from utils.logger import get_logger
from core.target_reference import TARGET_QUESTIONS, resolve_target_reference
from core.command_spec import COMMAND_SPEC, file_request
from core.command_patterns import message_request, pdf_page_request, transfer_request
from core.command_parser import literal_operand, normalize, split_multi_step, session
from core.app_names import SITE_SHORTCUTS, is_known_app, resolve_app
from core.command_cache import route_cache
from core.context_state import ContextState
from core.conversation import is_foreground_app_question, is_information_request, question_body, question_words
from skills import match_skill

logger = get_logger(__name__)

# -------------------------------------------------
# Extensible Lookup Tables (not hardcoded logic)
# -------------------------------------------------

_FOLDER_MAP = {
    "downloads": str(Path("~").expanduser() / "Downloads"),
    "desktop":   str(Path("~").expanduser() / "Desktop"),
    "documents": str(Path("~").expanduser() / "Documents"),
    "pictures":  str(Path("~").expanduser() / "Pictures"),
    "music":     str(Path("~").expanduser() / "Music"),
    "videos":    str(Path("~").expanduser() / "Videos"),
    "home":      str(Path("~").expanduser()),
}

_FILE_EXTS = (
    ".pdf", ".txt", ".docx", ".xlsx", ".pptx", ".csv",
    ".py", ".js", ".ts", ".html", ".css", ".json", ".md", ".xml", ".yaml", ".yml",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg",
    ".mp4", ".mp3", ".wav", ".avi", ".mkv", ".mov",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".exe", ".bat", ".msi", ".sh",
    ".log", ".ini", ".cfg", ".conf", ".env",
)

_MEDIA_KEYWORDS = {
    "play": "play", "pause": "pause", "stop": "stop",
    "next": "next", "previous": "previous", "skip": "next",
    "volume up": "volume_up", "turn up": "volume_up", "louder": "volume_up",
    "volume down": "volume_down", "turn down": "volume_down", "quieter": "volume_down",
    "mute": "mute", "unmute": "mute", "resume": "play",
}

_GREETINGS = (
    "hi", "hello", "hey", "what's up", "whats up", "sup",
    "good morning", "good evening", "good afternoon",
    "how are you", "how r u", "how are u", "you there",
    "are you there", "wake up", "thanks", "thank you",
    "bye", "goodbye", "see you", "good night",
    "yo", "hola",
)

_PLACEHOLDER_FIELDS = ("path", "name", "src", "dest", "new_name", "root_path")


# -------------------------------------------------
# Target Intelligence (Phase 2)
# -------------------------------------------------

def _classify_target(target: str) -> str:
    t = target.lower().strip()
    if t.startswith("http://") or t.startswith("https://"):
        return "url"
    if any(ext in t for ext in (".com", ".org", ".net", ".io", ".dev", ".co", ".tv", ".me")):
        return "url"
    if t in SITE_SHORTCUTS:
        return "url"
    if any(t.endswith(ext) for ext in _FILE_EXTS):
        return "file"
    if t in _FOLDER_MAP or any(kw in t for kw in ("folder", "directory", "dir")):
        return "folder"
    return "unknown"


def _resolve_url(target: str) -> str:
    t = target.lower().strip()
    if t.startswith("http://") or t.startswith("https://"):
        return t
    if t in SITE_SHORTCUTS:
        return SITE_SHORTCUTS[t]
    
    # Improved YouTube Search Pattern
    yt_search = re.match(r"(?:youtube|play)\s*(?:on\s+youtube|for|of)?\s*(.+)$", t)
    if "youtube" in t and yt_search:
        query = yt_search.group(1).strip().replace(" ", "+")
        return f"https://www.youtube.com/results?search_query={query}"

    if any(ext in t for ext in (".com", ".org", ".net", ".io", ".dev", ".co", ".tv", ".me")):
        return f"https://{t}" if not t.startswith("www.") else f"https://{t}"
    return f"https://www.google.com/search?q={target.replace(' ', '+')}"


def _resolve_folder(target: str) -> str:
    t = target.lower().strip()
    t = re.sub(r"\s*(folder|directory|dir)$", "", t).strip()
    return _FOLDER_MAP.get(t, target)





# -------------------------------------------------
# Build helpers
# -------------------------------------------------

def _build(action: str, target: str, message: str, extra: Optional[dict] = None) -> Dict:
    result = {"action": action, "target": target, "message": message, "type": "system"}
    if extra:
        result["extra"] = extra
    return result


def _clean(val: str) -> str:
    value = val.strip()
    if len(value) > 1 and value[0] in {"'", '"'} and value[-1] == value[0]:
        return value[1:-1]
    return value


def _phrase_to_regex(phrase: str) -> re.Pattern[str]:
    pattern = re.escape(phrase.lower()).replace(r"\ ", r"\s+")
    for field in _PLACEHOLDER_FIELDS:
        # A quoted operand may itself contain separators such as " to " or " in ".
        operand = rf"""(?P<{field}>"[^"]+"|'[^']+'|[^"'\s][^"]*?)"""
        pattern = pattern.replace(re.escape("{" + field + "}"), operand)
    return re.compile(rf"^{pattern}$", re.I)


_FILE_PATTERNS = tuple(
    (spec["action"], _phrase_to_regex(phrase)) for spec in COMMAND_SPEC for phrase in spec["phrases"]
)


def _build_file_command(action: str, groups: Dict[str, str]) -> Dict[str, str]:
    cleaned = {k: _clean(v) for k, v in groups.items()}
    for key in ("root_path", "path"):
        if key in cleaned and action in {"search_file", "list_files", "create_folder"}:
            cleaned[key] = _FOLDER_MAP.get(cleaned[key].casefold(), cleaned[key])
    extra_map = {
        "list_files":    lambda c: {"target": c.get("path", ""), "extra": {}},
        "create_folder": lambda c: {"target": c.get("name", ""), "extra": {"path": c.get("path", "")}},
        "delete_file":   lambda c: {"target": c.get("path", ""), "extra": {}},
        "move_file":     lambda c: {"target": c.get("dest", ""), "extra": {"source": c.get("src", "")}},
        "copy_file":     lambda c: {"target": c.get("dest", ""), "extra": {"source": c.get("src", "")}},
        "rename_file":   lambda c: {"target": c.get("path", ""), "extra": {"new_name": c.get("new_name", "")}},
        "search_file":   lambda c: {"target": c.get("name", ""), "extra": {"root_path": c.get("root_path", "")}},
        "file_info":     lambda c: {"target": c.get("path", ""), "extra": {}},
    }
    mapper = extra_map.get(action)
    if mapper:
        result = mapper(cleaned)
        return {"action": action, "target": result["target"], "extra": result["extra"],
                "type": "file", "message": action.replace("_", " ").title()}
    return {"action": "unknown", "target": "", "extra": {}, "type": "file", "message": "Unknown file command"}


def _match_file_command(text: str) -> Dict | None:
    body = file_request(text)
    if not body:
        return None
    for action, pattern in _FILE_PATTERNS:
        match = pattern.fullmatch(body)
        if match and (match.groupdict() or body.lower() == "list files"):
            return _build_file_command(action, match.groupdict())
    return _build("clarify", "", "Please repeat the file command with complete names and matching quotes.")


# -------------------------------------------------
# SINGLE-STEP ROUTER (internal)
# -------------------------------------------------

def target_reply(operation: str, reply: str, *, answer_only: bool = False) -> dict | None:
    """Bind a concrete answer without reinterpreting the answer as command syntax."""
    value = reply.strip()
    if not answer_only and message_request(value):
        return None
    if operation == "explain":
        # An answer to "which topic?" is data, including short app names.
        # Explicit commands at normal input length can start a new interaction.
        words = value.casefold().strip().rstrip(".!?")
        command = re.fullmatch(r"(?:open|launch|close) (.+)", words)
        if not answer_only and (
            words in {"stop", "cancel", "abort", "stop everything", "kill task"}
            or (command and is_known_app(command[1]))
        ):
            return None
        return _build("explain_topic", value, "Explaining the supplied topic")
    if operation in {"download_file", "download_video"}:
        if re.fullmatch(r"https?://\S+", value, re.I):
            return _build(operation, value, "Checking the supplied download address")
    elif operation == "type":
        # Quoting distinguishes literal data (including commands and punctuation)
        # from cancellation or a new instruction. A declarative reply is also explicit.
        if len(value) > 2 and value[0] in {'"', "'"} and value[-1] == value[0]:
            return _build("type_text", value[1:-1], "Typing the supplied text")
        declaration = re.fullmatch(r"the (?:text|label|value|word|phrase|message) is (.+?)\.?", value, re.I)
        if declaration:
            return _build("type_text", declaration[1], "Typing the supplied text")
    else:
        value = re.sub(r"^(?:I meant|I mean|use)\s+", "", value, flags=re.I)
        name = re.sub(r"[, ]+please[.!]?$", "", value.casefold()).strip().removesuffix(".")
        replacement = re.fullmatch(r"(open|launch|start|close|terminate) (.+?) instead[.!]?", name)
        if replacement and is_known_app(replacement[2]):
            operation = "close" if replacement[1] in {"close", "terminate"} else "open"
            name = replacement[2]
        if is_known_app(name):
            if operation == "close":
                return _build("kill_process", resolve_app(name), f"Closing {name}")
            return _build("open_app", name, f"Opening {name}")
        if operation == "open":
            if value.lower().startswith(("https://", "http://")):
                return _build("open_url", value, "Opening the supplied URL")
            if Path(value).is_absolute() or PureWindowsPath(value).is_absolute():
                return _build("open_dynamic", value, "Opening the supplied path", {"resolved_type": "file"})
    if answer_only:
        return _clarify_target(operation)
    # An unrecognized reply is still missing the requested value. Only hand a
    # recognized new command to the router, never an ambiguous reply to a planner.
    new_command = route_command(reply)
    if isinstance(new_command, list):
        recognized = all(step["action"] not in {"unknown", "noop"} for step in new_command)
    else:
        recognized = new_command["action"] not in {"unknown", "noop"}
    return None if recognized else _clarify_target(operation)


def _clarify_target(operation: str) -> dict:
    return _build("clarify", "", TARGET_QUESTIONS[operation], {"operation": operation})


def route_step(normalized: str, current_app: str | None = None) -> Dict:
    """Route a single normalized command string. Used internally by route_command."""

    if current_app:
        current_app = resolve_app(current_app)
    arithmetic = re.fullmatch(r"(?:calculate|compute)\s+(.+?)\??", normalized, re.I)
    if not arithmetic:
        arithmetic = re.fullmatch(r"(?:what is |what's )?([0-9.()+*/% ^-]{1,256})\??", normalized)
        if arithmetic and (not re.search(r"\d", arithmetic[1]) or not re.search(r"[+*/%^]|(?<=\d)\s*-", arithmetic[1])):
            arithmetic = None
    if arithmetic:
        return _build("calculate", arithmetic[1], "Calculating locally")
    if normalized in {"file conversions", "convert file", "conversion options", "what files can you convert",
                      "what files can you convert?"}:
        return _build("conversion_help", "", "Checking local formats")
    if normalized in {"system check", "run system check"}:
        return _build("system_check", "", "Checking local setup")
    selection = pdf_page_request(normalized)
    if selection:
        source, pages = selection
        if not source or not pages:
            return _build("clarify", "", 'Try Extract pages 1,3-5 from "report.pdf" to TXT.')
        return _build("convert_to_txt", source, "Checking the PDF page selection", {"pages": pages})
    transfer = transfer_request(normalized)
    if transfer:
        action, target = transfer
        if not target:
            return _clarify_target(action)
        return _build(action, target, "Checking the supplied file or address")
    operand = literal_operand(normalized)
    if operand:
        if operand.action == "click_element":
            return _build("click_element", operand.target, "Checking the named Windows control")
        if operand.action == "press_key":
            return _build("press_key", operand.target, "Requesting keyboard shortcut approval")
        if operand.action == "type":
            if not operand.target:
                return _clarify_target("type")
            return _build("type_text", operand.target, "Typing the supplied text")
        if operand.action == "open_file":
            extra = {"resolved_type": "file"}
            if operand.app:
                extra["app"] = operand.app
            return _build("open_dynamic", operand.target, "Opening the supplied local path", extra)
        extra = {"resolved_type": "url"}
        app = operand.app or (current_app if current_app in {"chrome", "msedge", "firefox", "brave", "opera"} else None)
        if app:
            extra["app"] = app
        return _build("open_dynamic", operand.target, "Opening the supplied URL", extra)

    if not normalized:
        return _build("noop", "", "Empty command.")

    words = question_words(normalized)
    if re.fullmatch(
        r"(?:(?:describe|read|analy[sz]e) (?:my|the|this) screen|what(?: is|'s) on (?:my|the) screen|what do you see)[?.!]?",
        words,
    ):
        return _build("describe_screen", "", "Describing the current screen")

    if is_foreground_app_question(normalized):
        return _build("get_active_app", "", "Checking the foreground application")

    if is_information_request(normalized):
        # Only explicit observation requests select a screen/page skill here.
        # A skill phrase inside a quoted example or question is ordinary text.
        from skills.code_buddy import SKILL_PATTERNS as code_patterns
        if any(re.fullmatch(pattern, words) for pattern in code_patterns):
            return _build("skill:code_buddy", normalized, "Inspecting the supplied code request")
        page_request = question_body(normalized)
        if re.fullmatch(r"summarize\s+(?:(?:(?:this|the)\s+)?(?:page|website|article)"
                        r"(?:\s+https?://\S+)?|https?://\S+)", page_request, re.I):
            return _build("skill:browser", page_request, "Reading the requested page")
        if words.startswith(("what is ", "who is ")):
            lookup = re.search(r"\b(?:what|who)\s+is\s+(.+)", normalized, re.I | re.S)
            if lookup:
                return _build("quick_search", lookup[1].strip().removesuffix("?"), "Searching for the requested topic")
        if words in _GREETINGS:
            return _build("chat", normalized, "Greeting")
        return _build("ai_chat", normalized, "Answering the question")

    if message_request(normalized):
        return _build("skill:communication", normalized, "Review the recipient and message")

    from config import LOG_COMMAND_TEXT
    if LOG_COMMAND_TEXT:
        logger.parsed(normalized)
    else:
        logger.debug("[ROUTER] Parsing command (%d characters)", len(normalized))

    # -- 1. Greetings ------------------------------------------
    if normalized in _GREETINGS or any(normalized.startswith(g) for g in _GREETINGS):
        return _build("chat", normalized, "Greeting")

    # -- 1.2. Stop / Cancel (High Priority Reset) --------------
    if normalized in ("stop", "kill task", "shut up", "abort", "cancel", "stop everything", "reset"):
        return _build("stop", "", "Sir, I am stopping all current tasks.")

    reference = resolve_target_reference(normalized, current_app)
    if reference:
        operation, target = reference
        if target:
            return _build("kill_process", target, f"Closing {target}")
        return _clarify_target(operation)

    # Keep file search local even when a broader browser skill also matches.
    file_cmd = _match_file_command(normalized)
    if file_cmd:
        return file_cmd

    # Other skills
    skill_match = match_skill(normalized)
    if skill_match:
        return _build(
            f"skill:{skill_match['skill_name']}",
            normalized,
            skill_match['description'],
        )

    # -- 4. n8n workflows --------------------------------------
    if normalized.startswith("send to telegram"):
        return _build("trigger_n8n", "send_to_telegram", "Running workflow")
    if normalized.startswith("backup file"):
        return _build("trigger_n8n", "backup_files", "Running workflow")
    wf = re.match(r"^run workflow\s+(.+)$", normalized)
    if wf:
        return _build("trigger_n8n", wf.group(1).strip(), "Running workflow")

    # -- 5. Navigation -----------------------------------------
    nav = re.match(r"^(?:go to|take me to|navigate to|open my)\s+(.+)$", normalized)
    if nav:
        target = nav.group(1).strip()
        ttype = _classify_target(target)
        if ttype == "url":
            return _build("open_dynamic", _resolve_url(target), f"Opening {target}",
                          extra={"resolved_type": "url"})
        return _build("open_folder", _resolve_folder(target), f"Opening {target}")

    # -- 6. Dynamic Open: open <target> on/in <app> ------------
    open_with = re.match(
        r"^(?:open|launch|start)\s+(.+?)\s+(?:on|in|with|using)\s+(.+)$", normalized
    )
    if open_with:
        target = open_with.group(1).strip()
        app = open_with.group(2).strip()
        ttype = _classify_target(target)
        exe = resolve_app(app)

        if ttype in ("url", "unknown"):
            url = _resolve_url(target)
            return _build("open_dynamic", url, f"Opening {target} in {app}",
                          extra={"app": exe, "resolved_type": "url"})
        elif ttype == "file":
            return _build("open_dynamic", target, f"Opening {target} in {app}",
                          extra={"app": exe, "resolved_type": "file"})
        else:
            return _build("open_folder", _resolve_folder(target), f"Opening folder {target}")

    # -- 7. Open folder <name> ---------------------------------
    folder_match = re.match(r"^(?:open|launch|start)\s+folder\s+(.+)$", normalized)
    if folder_match:
        target = folder_match.group(1).strip().strip("'\"")
        return _build("open_folder", _resolve_folder(target), f"Opening folder {target}")

    # -- 8. Open <target> (generic — dynamic type detection) ---
    open_generic = re.match(r"^(?:open|launch|start)\s+(.+)$", normalized)
    if open_generic:
        target = open_generic.group(1).strip()
        ttype = _classify_target(target)

        # Context awareness: if last command was a browser, reuse it
        ctx_app = current_app if current_app in {"chrome", "msedge", "firefox", "brave", "opera", "code", "explorer"} else None

        if ttype == "url":
            url = _resolve_url(target)
            extra = {"resolved_type": "url"}
            if ctx_app and ctx_app in ("chrome", "msedge", "firefox", "brave"):
                extra["app"] = ctx_app
            return _build("open_dynamic", url, f"Opening {target}", extra=extra)
        elif ttype == "file":
            extra = {"resolved_type": "file"}
            if ctx_app:
                extra["app"] = ctx_app
            return _build("open_dynamic", target, f"Opening file {target}", extra=extra)
        elif ttype == "folder":
            return _build("open_folder", _resolve_folder(target), f"Opening {target}")
        else:
            # Unknown: treat as app launch
            return _build("open_app", target, f"Opening {target}")

    # -- 9. Media Controls -------------------------------------
    for phrase, action_key in _MEDIA_KEYWORDS.items():
        if re.search(rf"\b{re.escape(phrase)}\b", normalized):
            return _build("media_control", action_key, f"Executing: {action_key}")

    # -- 10. Power Controls ------------------------------------
    if re.search(r"\b(lock|lock\s+(pc|computer|screen|workstation))\b", normalized):
        return _build("power_state", "lock", "Locking workstation")
    if re.search(r"\b(sleep|suspend|hibernate)\s*(pc|computer|laptop)?\b", normalized):
        return _build("power_state", "sleep", "Putting system to sleep")
    if re.search(r"\b(shutdown|shut down|power off|turn off)\s*(pc|computer|laptop)?\b", normalized):
        return _build("power_state", "shutdown", "Shutting down")
    if re.search(r"\b(restart|reboot)\s*(pc|computer|laptop)?\b", normalized):
        return _build("power_state", "restart", "Restarting")

    # -- 11. Vision / Screen -----------------------------------
    if re.search(r"\b(capture screen|take screenshot|screenshot|what is on my screen|see my screen|what do you see)\b", normalized):
        return _build("capture_screen", "", "Capturing screen context")

    # -- 12. Web Search ----------------------------------------
    search_match = re.match(
        r"^(?:search for|search the web for|search|what is|who is|look up|google|search google)\s+(.+)$",
        normalized
    )
    if search_match:
        q = search_match.group(1).strip()
        if q:
            return _build("quick_search", q, f"Searching web for: {q}")

    # -- 13. Close / Kill App ----------------------------------
    close_match = re.match(r"^(?:close|kill|stop|terminate|exit)\s+(?:the\s+)?(?:app|application|process|program)?\s*(.+)$", normalized)
    if close_match:
        target = close_match.group(1).strip()
        if target in {"it", "this", "that", "this app", "that app"}:
            if not current_app:
                return _clarify_target("close")
            target = current_app
        
        exe = resolve_app(target)
        return _build("kill_process", exe, f"Closing {target}")

    # -- 14. Unmatched commands are questions/plans, not implicit Python.
    # Running generated code requires an explicit request and separate opt-ins.
    logger.info("[ROUTER] No deterministic match; requesting a validated plan.")
    if normalized.startswith(("run generated python to ", "execute generated python to ")):
        return _build("skill:system_agent", normalized, "Model-generated Python execution requested.")
    return _build("unknown", "", "No deterministic action matched.")


# -------------------------------------------------
# PUBLIC API
# -------------------------------------------------

def route_command(text: str, *, context: ContextState | None = None) -> Dict | List[Dict]:
    """
    Route a natural language command to structured action(s).

    Returns a single dict for simple commands, or a list of dicts
    for multi-step commands ("open chrome and search youtube").

    Includes LRU cache (Phase 11) and multi-step splitting (Phase 5).
    """
    # Phase 11: Check cache first
    current_app = context.current_app if context is not None else session.last_app
    key = (text, current_app)
    cached = route_cache.get(key)
    if cached is not None:
        return cached

    steps = split_multi_step(text)
    if any(message_request(step) for step in steps):
        routes = [route_step(step, current_app) for step in steps]
        return routes[0] if len(routes) == 1 else routes

    from config import LOG_COMMAND_TEXT
    if LOG_COMMAND_TEXT:
        logger.input(text)

    if len(steps) <= 1:
        # Single command
        normalized = steps[0] if steps else ""
        result = route_step(normalized, current_app)
        route_cache.put(key, result)
        return result
    else:
        # Multi-step: route each independently
        results = [route_step(step, current_app) for step in steps]
        route_cache.put(key, results)
        return results
