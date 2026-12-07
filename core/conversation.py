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


def is_information_request(text: str) -> bool:
    """An explanatory topic may contain conjunctions or mention tool names."""
    return question_words(text).startswith((
        "explain ", "tell me about ", "why ", "how ", "what are ", "what is ",
        "who is ", "what does ", "describe ", "define ", "summarize ", "compare ",
        "help me understand ", "give me an example of ", "show me an example of ",
    ))
