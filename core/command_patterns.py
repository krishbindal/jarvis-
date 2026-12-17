"""Shared prefixes, explicit file transfers and local media conversions."""
import re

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
    r"""convert\s+(?P<quote>["']?)(?P<path>.+)(?P=quote)\s+to\s+(?P<format>mp3|pdf)$""", re.I
)


def transfer_request(text: str) -> tuple[str, str] | None:
    match = _TRANSFER.fullmatch(text)
    if match:
        video = (match["kind"] or "").lower().endswith("video")
        return ("download_video" if video else "download_file"), match["url"] or ""
    match = _CONVERSION.fullmatch(text)
    if match:
        return "convert_to_" + match["format"].lower(), match["path"]
    return None
