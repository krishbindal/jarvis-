"""Shared prefixes, explicit file transfers and local media conversions."""
import re

from core.conversion_catalog import SOURCES

FILLER_PHRASES = (
    "can you ", "could you ", "would you ", "will you ",
    "i want you to ", "i need you to ", "i'd like you to ",
    "please ", "now ", "just ", "go ahead and ",
    "for me ", "kindly ", "try to ", "i want to ",
    "let's ", "let me ", "help me ",
)

_LEADING_FILLERS = "|".join(re.escape(phrase.strip()) for phrase in FILLER_PHRASES)
COMMAND_PREFIX = rf"^(?:(?:(?:hey |ok |okay )?jarvis[,!]?|{_LEADING_FILLERS})\s+)*"


_TRANSFER = re.compile(
    COMMAND_PREFIX +
    r'download(?:\s+(?P<kind>file|(?:youtube\s+)?video))?(?:\s+from)?'
    r"""(?:\s+(?P<quote>["']?)(?P<url>https?://[^\s"']+)(?P=quote))?$""", re.I
)
_CONVERSION = re.compile(
    COMMAND_PREFIX +
    r"""convert\s+(?P<quote>["']?)(?P<path>.+)(?P=quote)\s+to\s+(?P<format>[a-z0-9]{2,10})$""", re.I
)


_EXTRACT = re.compile(COMMAND_PREFIX + r"extract\s+pages?\b", re.I)


def pdf_page_request(text: str) -> tuple[str, str] | None:
    """Keep incomplete page commands local and never silently convert a whole PDF."""
    prefix = _EXTRACT.match(text)
    if not prefix:
        return None
    match = re.fullmatch(
        r"""\s+([0-9, \t-]{1,256})\s+from\s+(["']?)(.+\.pdf)\2(?:\s+to\s+(?:txt|text))?""",
        text[prefix.end():], re.I,
    )
    return (match[3], match[1].strip()) if match else ("", "")


def transfer_request(text: str) -> tuple[str, str] | None:
    match = _TRANSFER.fullmatch(text)
    if match:
        video = (match["kind"] or "").lower().endswith("video")
        return ("download_video" if video else "download_file"), match["url"] or ""
    match = _CONVERSION.fullmatch(text)
    if match:
        fmt = match["format"].lower()
        fmt = {"jpeg": "jpg", "text": "txt"}.get(fmt, fmt)
        if fmt not in SOURCES:
            return "unsupported_conversion", fmt
        return "convert_to_" + fmt, match["path"]
    return None


# A communication body consumes the remainder of its command. Embedded
# connectors and action verbs belong to the recipient, never to the planner.
_CONTACT = r"([+\w][\w .+'-]{0,79}?)"
MESSAGE_PATTERNS = [
    COMMAND_PREFIX + r"(?:send\s+)?(?:an\s+)?email\s+to\s+([\w.+-]+@[\w.-]+\.\w+)\s+(?:saying|content|message)\s+([\s\S]+)$",
    COMMAND_PREFIX + r"(?:send\s+)?(?:a\s+)?whatsapp\s+(?:message\s+)?(?:to\s+)?" + _CONTACT
    + r"\s+(?:saying|content|message)\s+([\s\S]+)$",
    COMMAND_PREFIX + r"(?:message|text|tell)\s+" + _CONTACT + r"\s+(?:saying|that|message)\s+([\s\S]+)$",
    COMMAND_PREFIX + r"whatsapp\s+(\+[0-9]{8,15})\s+([\s\S]+)$",
]


def message_request(text: str) -> tuple[str, str, str] | None:
    for index, pattern in enumerate(MESSAGE_PATTERNS):
        match = re.fullmatch(pattern, text.strip(), re.I)
        if match:
            return ("email" if index == 0 else "whatsapp"), match[1], match[2].strip()
    return None
