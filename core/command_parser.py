"""
Command Parser — NLP pre-processing, multi-step splitting, and context awareness.

Phase 5: Multi-step command support
Phase 6: Context awareness (session memory)
Phase 9: Command normalization
"""

from __future__ import annotations

import re
import threading
from collections import deque
from typing import Dict, List, NamedTuple, Optional

from core.app_names import SITE_SHORTCUTS, resolve_app
from core.command_spec import file_request
from core.conversation import is_information_request
from core.command_patterns import COMMAND_PREFIX, FILLER_PHRASES, message_request, pdf_page_request, transfer_request


# --------------------------------------------------------─
# NLP Normalization (Phase 9)
# --------------------------------------------------------─

_STOP_WORDS = ("please", "jarvis", "hey jarvis", "okay jarvis", "ok jarvis")

def normalize(text: str) -> str:
    """Normalize a raw command string: lowercase, strip fillers, collapse whitespace."""
    cleaned = text.strip().lower()

    # Remove stop words
    for word in _STOP_WORDS:
        cleaned = cleaned.replace(word, "")

    # Strip leading filler phrases (can chain: "can you please just open...")
    changed = True
    while changed:
        changed = False
        cleaned = re.sub(r"\s+", " ", cleaned).strip()  # collapse between iterations
        for filler in FILLER_PHRASES:
            if cleaned.startswith(filler):
                cleaned = cleaned[len(filler):]
                changed = True
                break

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


_COMMAND_TOKEN = re.compile(r"""["']|\s+(?:and then|and also|after that|then|also|and|next)\s+""", re.I)
_OPERAND_PREFIX = re.compile(
    COMMAND_PREFIX +
    r"(?P<verb>click|press|type|paste|enter|insert|open|launch|start|visit|navigate to|go to|take me to)\s+(?P<value>.+)$", re.I | re.S
)


class LiteralOperand(NamedTuple):
    action: str
    target: str
    app: str = ""


_NAMED_KEYS = frozenset("""
    alt backspace capslock command control ctrl delete del down end enter esc escape
    home insert left option pagedown pageup pause pgdn pgup return right shift space
    tab up win winleft winright
""".split())


def _explicit_key(value: str) -> str | None:
    # Only an explicit operand belongs here. Keep button descriptions and
    # application-specific instructions available to the other command routes.
    value = re.sub(r"\s+in the (?:active|focused) (?:window|field)[.!?]?$", "", value, flags=re.I)
    named = re.fullmatch(r"(?:the\s+)?(.+?)\s+key[.!?]?", value, re.I)
    if named:
        value = named[1]
    value = re.sub(r"\s*\+\s*", "+", value)
    if len(value) > 1 and value[-2].isalnum() and value[-1] in ".!?":
        value = value[:-1]
    if not value or any(char.isspace() for char in value):
        return None
    if (named or "+" in value or len(value) == 1 or value.lower() in _NAMED_KEYS
            or re.fullmatch(r"f[0-9]{1,2}", value, re.I)):
        return value
    return None


def literal_operand(command: str) -> LiteralOperand | None:
    """Preserve explicit control names, keyboard operands and URLs before normalization."""
    match = _OPERAND_PREFIX.fullmatch(command.strip())
    if not match:
        return None
    value = match["value"]
    if match["verb"].lower() == "click":
        element = re.fullmatch(r"(?:the )?(?:element|control|automationid)\s+(.+)", value, re.I)
        button = re.fullmatch(r"(?:the )?(.+?)\s+button[.!?]?", value, re.I)
        if element or button:
            value = (element or button)[1].strip()
        elif value[0] not in {'"', "'"}:
            return None
        if value[0] in {'"', "'"}:
            literal = re.fullmatch(r"""(["'])(.+)\1[.!?]?""", value)
            value = literal[2] if literal else ""
        return LiteralOperand("click_element", value)
    if match["verb"].lower() == "press":
        key = _explicit_key(value)
        return LiteralOperand("press_key", key) if key is not None else None
    if match["verb"].lower() in {"type", "paste", "enter", "insert"}:
        value = re.sub(r"^(?:the (?:exact )?text|exactly)\s+(?=[\"'])", "", value, flags=re.I)
        if value[0] in {'"', "'"}:
            if len(value) >= 2 and value[-1] == value[0]:
                return LiteralOperand("type", value[1:-1])
            return LiteralOperand("type", "")  # Wait for a complete literal.
    else:
        if match["verb"].lower() in {"open", "launch", "start"}:
            # Quotes delimit the path when it contains a connector or
            # preposition. Preserve case and repeated spaces in file names.
            quoted = re.fullmatch(r"""(["'])(.+)\1(?:\s+(?:in|with|using)\s+([\w .-]+))?""", value, re.I)
            path = quoted[2] if quoted else value
            if re.match(r"^(?:[a-zA-Z]:[/\\]|[/\\])", path):
                if quoted:
                    app = resolve_app(quoted[3]) if quoted[3] else ""
                    return LiteralOperand("open_file", path, app)
                app_match = re.fullmatch(r"(.+\.\w+)\s+(?:in|with|using)\s+([\w .-]+)", path, re.I)
                if app_match:
                    return LiteralOperand("open_file", app_match[1], resolve_app(app_match[2]))
                return LiteralOperand("open_file", path)
        url = re.fullmatch(r"(https?://\S+)(?:\s+(?:in|on|with|using)\s+([\w .-]+))?", value, re.I)
        if url:
            return LiteralOperand("open_url", url[1], resolve_app(url[2]) if url[2] else "")
        # Shared by both planners. Preserve desktop intents for apps with web versions.
        site = re.fullmatch(r"([a-z]+)(?:\s+(?:in|on|with|using)\s+([\w .-]+))?", value, re.I)
        if site and site[1].casefold() in SITE_SHORTCUTS:
            name = site[1].casefold()
            desktop = match["verb"].casefold() in {"open", "launch", "start"}
            if name == "instagram" and desktop:
                return None  # Its own skill distinguishes desktop, profiles and explicit web consent.
            if desktop and not site[2] and name in {"spotify", "whatsapp", "netflix", "x"}:
                return None
            return LiteralOperand("open_url", SITE_SHORTCUTS[name], resolve_app(site[2]) if site[2] else "")
    return None


def split_multi_step(text: str, *, preserve_case: bool = False) -> List[str]:
    """Split connectors outside quoted spans, leaving explicit operands intact."""
    if is_information_request(text):
        return [text.strip()]
    parts = []
    start = 0
    quote = None
    for token in _COMMAND_TOKEN.finditer(text):
        value = token.group()
        if value in {'"', "'"}:
            pos = token.start()
            if value == "'" and pos and text[pos - 1].isalnum() and (
                quote is None or text[pos + 1:pos + 2].isalnum()
            ):
                continue  # Apostrophe inside a word.
            slash = pos
            while slash and text[slash - 1] == "\\":
                slash -= 1
            if (pos - slash) % 2:
                continue
            if quote == value:
                quote = None
            elif quote is None:
                quote = value
        elif quote is None:
            if message_request(text[start:]):
                break
            if is_information_request(text[start:token.start()]):
                break  # The rest belongs to the question, including mentioned actions.
            if value.strip().lower() == "and" and text[start:token.start()].lower().endswith("go ahead"):
                continue
            parts.append(text[start:token.start()])
            start = token.end()
    parts.append(text[start:])
    result = []
    for part in parts:
        part = part.strip()
        cleaned = part if (literal_operand(part) or pdf_page_request(part) or transfer_request(part) or file_request(part)
                           or message_request(part) or is_information_request(part)) else normalize(part)
        if cleaned:
            result.append(part if preserve_case else cleaned)
    return result


# --------------------------------------------------------─
# Session Context (Phase 6)
# --------------------------------------------------------─

class SessionContext:
    """
    Tracks recent command context within a session for intelligent continuity.

    Examples of context-aware behavior:
        User: "open chrome"       => last_app = "chrome"
        User: "open youtube"      => uses chrome context => opens youtube IN chrome
        User: "go to github.com"  => uses chrome context => opens github IN chrome
    """

    def __init__(self, max_history: int = 20):
        self._lock = threading.Lock()
        self._history: deque = deque(maxlen=max_history)
        self._last_app: Optional[str] = None
        self._last_action: Optional[str] = None
        self._last_target: Optional[str] = None

    def record(self, action: str, target: str, app: Optional[str] = None) -> None:
        """Record an executed command for context tracking."""
        with self._lock:
            self._history.append({
                "action": action,
                "target": target,
                "app": app,
            })
            if app or action in {"open_app", "open_url", "open_dynamic", "search", "kill_process"}:
                self._last_app = app
            self._last_action = action
            self._last_target = target

    @property
    def last_app(self) -> Optional[str]:
        with self._lock:
            return self._last_app

    @property
    def last_action(self) -> Optional[str]:
        with self._lock:
            return self._last_action

    @property
    def last_target(self) -> Optional[str]:
        with self._lock:
            return self._last_target

    @property
    def history(self) -> List[Dict]:
        with self._lock:
            return list(self._history)

    def get_context_app(self) -> Optional[str]:
        """
        Get the most recently used app if it was a browser or editor,
        so follow-up commands can reuse it.
        """
        with self._lock:
            if self._last_app and self._last_app in (
                "chrome", "msedge", "firefox", "brave", "code", "explorer"
            ):
                return self._last_app
        return None

    def clear(self) -> None:
        with self._lock:
            self._history.clear()
            self._last_app = None
            self._last_action = None
            self._last_target = None


# Global session context (lives for the runtime of Jarvis)
session = SessionContext()
