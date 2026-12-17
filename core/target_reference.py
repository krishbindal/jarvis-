"""Shared handling for desktop instructions that omit a concrete target."""
import re
from urllib.parse import urlsplit

from core.app_names import app_operand
from core.command_parser import normalize
from core.target_safety import inspect_open_target


TARGET_QUESTIONS = {
    "download_file": "Which full HTTP or HTTPS file address should I download?",
    "download_video": "Which full YouTube URL should I download?",
    "close": "Which application should I close?",
    "open": "Which application, file or URL should I open?",
    "type": "What exact text should I type (in quotes to preserve punctuation)?",
}

_TARGET_REFERENCE = re.compile(
    r"(?P<verb>open|launch|start|bring up|close|terminate|kill|exit|stop)\s+"
    r"(?P<reference>it|this|that|(?:the|my|our|this|that|a|an)\s+"
    r"(?:(?:other|previous|different|usual)\s+)?"
    r"(?:one|app|application|program|utility|process|browser|editor|page|website|document|file)"
    r"(?: (?:i|we) (?:meant|mentioned|used|selected|discussed)\b[^.!?]*)?)"
    r"[.!?]?"
)


_MISSING_TEXT = re.compile(
    r"(?:type|enter|paste|insert|write) (?:the|that|this|my|our) "
    r"(?:text|label|value|sentence|word|phrase|message|code)"
    r"(?: here| there| (?:in|into) (?:the |this |that )?(?:focused |active )?(?:field|box|window))?[.!?]?"
)
_UNNAMED_SITE = re.compile(
    r"(?:navigate to|go to|take me to|visit|open) (?:the|our|my|that|this) "
    r"(?:[\w-]+ ){0,3}(?:homepage|home page|website|site|portal)[.!?]?"
)


# Strip a trailing request for clarification only for reference recognition.
# A concrete filename or quoted typing instruction continues through the router.
_ASK_SUFFIX = re.compile(
    r"[.!?;,]\s*(?:(?:if (?:unclear|unsure|needed),? |please )?ask (?:me|us)\b[^.!?]*[.!?]?)$"
)
_BARE_OPERATIONS = {
    "open": "open", "launch": "open", "bring up": "open", "start": "open",
    "close": "close", "terminate": "close", "kill": "close",
    "type": "type", "paste": "type", "insert": "type",
}


def resolve_target_reference(command: str, current_app: str | None = None) -> tuple[str, str] | None:
    """Return the operation and grounded target, or an empty target to ask for one."""
    text = _ASK_SUFFIX.sub("", normalize(command)).strip()
    operation = _BARE_OPERATIONS.get(text.rstrip(".!?"))
    if operation:
        return operation, ""
    if _MISSING_TEXT.fullmatch(text):
        return "type", ""
    if _UNNAMED_SITE.fullmatch(text):
        return "open", ""
    reference = _TARGET_REFERENCE.fullmatch(text)
    if not reference:
        return None
    if reference["verb"] in {"close", "terminate", "kill", "exit", "stop"}:
        if current_app and reference["reference"] in {"it", "this", "that", "this app", "that app"}:
            return "close", current_app
        return "close", ""
    return "open", ""


URL_QUESTION = "Which full HTTP or HTTPS address should I use?"
_URL_TOKEN = re.compile(r"""(?<![\w:/])https?://[^\s<>"']+""", re.I)
_CURRENT_PAGE = re.compile(r"\b(?:this|current) (?:page|url|site|website)\b", re.I)


def _url_identity(value: str | None):
    if not inspect_open_target(value, "url")[0]:
        return None
    url = urlsplit(value)
    return url.scheme, url.netloc.lower(), url.path or "/", url.query, url.fragment


def has_grounded_url(target: str, command: str, current_url: str | None = None) -> bool:
    """Compare complete addresses, preserving path, query and fragment case."""
    identity = _url_identity(target)
    if identity is None:
        return False
    for match in _URL_TOKEN.finditer(command):
        token = match.group()
        if identity == _url_identity(token):
            return True
        # An unquoted URL at the end of a sentence may carry sentence punctuation.
        if match.end() == len(command) and identity == _url_identity(token.rstrip(".!,")):
            return True
    return bool(_CURRENT_PAGE.search(command) and identity == _url_identity(current_url))


def needs_url_clarification(action: str, target: str, command: str, current_url: str | None) -> bool:
    target = target.strip()
    if action == "open_app":
        target = app_operand(target)
    if action == "skill:browser":
        from skills.browser_agent import parse_browser_task
        task, target = parse_browser_task(target)
        if task not in {"navigate", "read"}:
            return False
    elif action in {"open_app", "open_dynamic"}:
        if not target.lower().startswith(("https://", "http://")):
            return False
    elif action not in {"open_url", "download", "download_file", "download_video"}:
        return False
    return not has_grounded_url(target, command, current_url)
