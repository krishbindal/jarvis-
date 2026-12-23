# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted reciprocal rank fusion from connectors/hybrid_search.py for local passages.
"""Use bounded, cited passages for wording checks. Never infer truth from overlap."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import html
import math
import re
import time

from core.command_control import cancelled_result, command_cancelled
from core.privacy import redact
from core.prompt_evidence import suspicious
from core.skill_policy import denial

_TTL = 15 * 60
_MAX_PASSAGE = 6000
_MARKUP = re.compile(r"</?(?:jats:)?(title|p|italic|bold|sec|abstract)>", re.I)
_END = re.compile(r"[.!?](?=\s|$)")
_STOP = frozenset("a an and are as at be by for from has have in is it of on or that the this to was were with".split())
_WORDS = re.compile(r"\w+(?:['’]\w+)?")
_NUMBER = re.compile(r"[+−-]?\d+(?:[.,]\d+)*%?")
_UNIT = re.compile(r"(?<=\d)\s*(°?[CF]|[kMGmµu]?(?:W(?:h)?|V|A|Hz|J|g|L|m|s)|kg|km/h|mph|ft|lb)\b")
_NEGATION = re.compile(r"\b(?:not|no|never|without|cannot|neither|nor)\b|n['’]t\b", re.I)
_HELP = "Run Research TOPIC or Verify DOI IDENTIFIER first, then try Show source 1 or Check claim followed by a statement."


def clean_passage(raw):
    if not isinstance(raw, str) or len(raw) > _MAX_PASSAGE:
        return ""
    text = " ".join(raw.split())
    if not text.isprintable() or suspicious(text) or redact(text) != text:
        return ""
    return text


def crossref_abstract(raw):
    """Accept only simple inline/paragraph tags. Never load XML or resolve entities."""
    if not isinstance(raw, str) or len(raw) > 8192:
        return ""
    raw = re.sub(r"^\s*<(?:jats:)?title>\s*abstract\s*</(?:jats:)?title>", "", raw, flags=re.I)
    text = _MARKUP.sub(lambda m: " " if m[1].lower() in {"title", "p", "sec", "abstract"} else "", raw)
    if "<" in text or ">" in text:
        return ""
    text = html.unescape(text)
    if "<" in text or ">" in text:
        return ""
    return clean_passage(text)


def openalex_abstract(index):
    """Restore word order only if the index covers each position exactly once."""
    if not isinstance(index, dict) or not 1 <= len(index) <= 1500:
        return ""
    words = {}
    size = 0
    for word, positions in index.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(positions, list) or not positions:
            return ""
        for pos in positions:
            size += len(word) + 1
            if (type(pos) is not int or not 0 <= pos < 1500 or pos in words or size > _MAX_PASSAGE + 1):
                return ""
            words[pos] = word
    if max(words) != len(words) - 1:
        return ""
    return clean_passage(" ".join(words[i] for i in range(len(words))))


@dataclass(frozen=True)
class Source:
    number: int
    title: str
    url: str
    origin: str
    text: str


def _terms(text):
    return [w for w in _WORDS.findall(text.casefold()) if w not in _STOP]


def _fuse(*scores):
    """Combine BM25 and adjacent-word rankings, omitting zero-score candidates."""
    total = Counter()
    for group in scores:
        for rank, (index, score) in enumerate(group.most_common(), 1):
            if score > 0:
                total[index] += 1 / (60 + rank)
    return [i for i, _ in total.most_common()]


def _rank(claim, sentences):
    terms = _terms(claim)
    wanted = set(terms)
    pairs = set(zip(terms, terms[1:]))
    documents = [_terms(row[1]) for row in sentences]
    frequencies = Counter(w for doc in documents for w in set(doc))
    count = len(documents)
    average = max(1, sum(map(len, documents)) / max(1, count))
    lexical, phrases = Counter(), Counter()
    for i, doc in enumerate(documents):
        overlap = wanted.intersection(doc)
        # Require a majority of distinct content terms and at least two matches.
        if len(overlap) < max(2, len(wanted) // 2 + 1):
            continue
        tf = Counter(doc)
        for word in sorted(overlap):
            df = frequencies[word]
            weight = math.log(1 + (count - df + 0.5) / (df + 0.5))
            lexical[i] += weight * tf[word] * 2.2 / (tf[word] + 1.2 * (0.25 + 0.75 * len(doc) / average))
        phrases[i] = len(pairs.intersection(zip(doc, doc[1:])))
    return _fuse(lexical, phrases)


def _wording(text):
    # Keep case, units, signs, qualifiers and internal punctuation intact.
    return " ".join(text.split()).removesuffix(".")


def _result(status, message, success=False, **data):
    return {"success": success, "status": status, "message": message, **data}


def check_passages(claim, sources):
    if not isinstance(claim, str) or len(claim) > 500 or not claim.isprintable() or not clean_passage(claim):
        return _result("invalid_claim", "Use one line of up to 500 characters without secrets or instructions.")
    if len(_WORDS.findall(claim)) < 2 or not _terms(claim):
        return _result("invalid_claim", "Enter a statement with at least two words.")
    sentences = []
    for source in sources:
        if command_cancelled():
            return cancelled_result()
        # Only complete sentences count. Ignore trailing partial excerpts.
        start = 0
        for part in _END.finditer(source.text):
            end = part.end()
            sentence = source.text[start:end].strip()
            start = end
            if 0 < len(sentence) <= 700:
                sentences.append((source, sentence, end - len(sentence), end))
    if not sentences:
        return _result("no_passages", "No usable sentences in these records. Publication metadata cannot establish a claim.")
    wording = _wording(claim)
    exact = [i for i, (_, text, _, _) in enumerate(sentences) if _wording(text) == wording]
    ranked = list(dict.fromkeys(exact + _rank(claim, sentences)))
    if command_cancelled():
        return cancelled_result()
    if not ranked:
        return _result("no_passage_match", "No close passage in the retrieved text. The claim remains unverified.")
    citations, lines, used = [], [], set()
    for i in ranked:
        source, quote, start, end = sentences[i]
        if source.number in used:
            continue
        used.add(source.number)
        flags = []
        if _NUMBER.findall(claim) != _NUMBER.findall(quote):
            flags.append("numbers differ")
        if _UNIT.findall(claim) != _UNIT.findall(quote):
            flags.append("units differ")
        if bool(_NEGATION.search(claim)) != bool(_NEGATION.search(quote)):
            flags.append("negation differs")
        kind = "matching sentence" if i in exact else "related wording"
        note = " • ".join([kind, *flags])
        citations.append({"source": source.number, "url": source.url, "quote": quote, "start": start,
                          "end": end, "origin": source.origin, "exact": i in exact, "flags": flags})
        lines.append(f"[{source.number}] {source.title[:160]} • {source.origin} • {note}\n“{quote}”\n{source.url}")
        if len(citations) >= 3:
            break
    message = ("Found the same sentence. A wording match does not verify the claim." if exact else
               "Related passages only. The claim remains unverified.")
    return _result("sentence_match" if exact else "related_passages", message, True,
                   output="\n\n".join(lines), citations=citations)


class ResearchSession:
    """Last approved direct research result per channel, owned by one serialized app worker."""
    def __init__(self):
        self._reports = {}

    def clear(self, channel):
        self._reports.pop(channel, None)

    def remember(self, channel, result):
        self.clear(channel)
        if not result.get("success") or command_cancelled():
            return
        rows = []
        for n, row in enumerate(result.get("sources", [])[:8], 1):
            text = "" if row.get("conflict") else clean_passage(row.get("excerpt"))
            rows.append(Source(n, row["title"], row["url"], row.get("passage_origin", "Wikipedia intro"), text))
        if rows:
            self._reports[channel] = time.monotonic() + _TTL, tuple(rows)

    def followup(self, channel, command):
        if command_cancelled():
            return cancelled_result()
        if re.fullmatch(r"clear\s+research[.!?]?", command, re.I):
            self.clear(channel)
            return _result("research_cleared", "Cleared this channel’s source list. Existing screen text remains visible.", True)
        blocked = denial("deep_research")
        if blocked:
            return blocked
        expires, sources = self._reports.get(channel, (0, ()))
        if not sources or time.monotonic() >= expires:
            self.clear(channel)
            return _result("research_missing", _HELP)
        match = re.fullmatch(r"show\s+source\s+#?([1-8]|one|two|three|four|five|six|seven|eight)[.!?]?", command, re.I | re.ASCII)
        if match:
            words = "one two three four five six seven eight".split()
            key = match[1].lower()
            n = int(key) if key.isdigit() else words.index(key) + 1
            if n > len(sources):
                return _result("invalid_source", f"Choose a source between 1 and {len(sources)}.")
            item = sources[n - 1]
            passage = f"{item.origin}\n{item.text}" if item.text else "Metadata only. No usable passage available."
            return _result("source_displayed", f"Source {n} from the last research request.", True,
                           output=f"[{n}] {item.title}\n{item.url}\n{passage}")
        match = re.fullmatch(r"(?:check|verify)\s+claim\b[: ]*(.*)", command, re.I | re.S)
        if match:
            return check_passages(match[1], sources)
        return _result("invalid_source", _HELP)
