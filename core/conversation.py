"""Recognize standalone requests to elaborate on an earlier explanation."""
import re


_POLITE = re.compile(
    r"^(?:(?:(?:hey |ok |okay )?jarvis[,!]?|(?:can|could|would|will) you|please)\s+)+", re.I
)

_FOLLOWUP = re.compile(
    r"what did you mean(?: by (?:that|this))?|why|why is that|is that always true"
    r"|(?:give|show) (?:me )?(?:(?:an?|one|another) )?(?:simple |simpler |concrete )?example(?: of (?:that|this|it))?"
    r"|tell me more(?: about (?:that|this|it))?"
    r"|(?:explain|say|rephrase|summarize) (?:that|this|it|your (?:last )?answer)"
    r"(?: again| more simply| in (?:plain english|simpler terms|more detail))?"
)


def question_body(text: str) -> str:
    return _POLITE.sub("", text.strip(), count=1)


def question_words(text: str) -> str:
    words = " ".join(text.casefold().split()).rstrip(".!?").strip()
    return question_body(words)


def is_explanation_followup(text: str) -> bool:
    return _FOLLOWUP.fullmatch(question_words(text)) is not None


_INTERROGATIVE = re.compile(
    r"^(?:(?:tell me )?(?:what|when|where|which|who|why|how|whether)\b|"
    r"(?:is|are|was|were|does|did|would|should|could|can) (?:it|this|that|there|i|we|my|the)\b|"
    r"do (?:i|we|you)\b)"
)
_FOREGROUND_APP = re.compile(
    r"(?:(?:what|which) (?:app(?:lication)?|window|program) is (?:currently )?(?:active|focused|in focus)"
    r"|what(?: is|'s) (?:my |the )?(?:currently )?(?:active|focused|foreground) (?:app(?:lication)?|program|window))"
)


def is_foreground_app_question(text: str) -> bool:
    return _FOREGROUND_APP.fullmatch(question_words(text).removeprefix("tell me ")) is not None


def is_information_request(text: str) -> bool:
    """Recognize a question before matching action words embedded in its subject."""
    words = question_words(text)
    return bool(_INTERROGATIVE.match(words)) or words.startswith((
        "explain ", "tell me about ", "describe ", "define ", "summarize ", "compare ",
        "help me understand ", "give me an example of ", "show me an example of ",
    ))
