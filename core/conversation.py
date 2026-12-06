"""Recognize standalone requests to elaborate on an earlier explanation."""
import re


_POLITE = re.compile(r"^(?:(?:can|could|would|will) you )?(?:please )?")
_FOLLOWUP = re.compile(
    r"what did you mean(?: by (?:that|this))?|why|why is that|is that always true"
    r"|(?:give|show) (?:me )?(?:(?:an?|one|another) )?(?:simple |simpler |concrete )?example(?: of (?:that|this|it))?"
    r"|tell me more(?: about (?:that|this|it))?"
    r"|(?:explain|say|rephrase|summarize) (?:that|this|it|your (?:last )?answer)"
    r"(?: again| more simply| in (?:plain english|simpler terms|more detail))?"
)


def question_words(text: str) -> str:
    words = " ".join(text.casefold().split()).rstrip(".!?").strip()
    return _POLITE.sub("", words, count=1)


def is_explanation_followup(text: str) -> bool:
    return _FOLLOWUP.fullmatch(question_words(text)) is not None
