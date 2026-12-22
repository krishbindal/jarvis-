# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted learning/routing/complexity.py for the desktop conversation path.
"""Deterministic query scoring. The score never authorizes a tool or cloud call."""
from dataclasses import dataclass
import re


_CODE = re.compile(r"```|`[^`]+`|\b(?:def|class|import|function|const|var|let)\s|->|=>|#include|System\.out", re.I)
_MATH = re.compile(r"\b(?:solve|integral|equation|proof|derivative|matrix|theorem|sigma|probability)\b", re.I)
_REASON = re.compile(r"\b(?:explain|analy[sz]e|compare|why|step[- ]by[- ]step|pros and cons|trade-?offs?|evaluate)\b", re.I)
_MULTI = re.compile(r"\bstep\s*\d|\b(?:and also|additionally|furthermore|then)\b|\b\d+\.\s", re.I)
_CREATIVE = re.compile(r"\b(?:create|design|draft|compose|write|generate)\b", re.I)


@dataclass(frozen=True)
class Complexity:
    score: float
    tier: str
    budget: int


def score_complexity(query):
    length = len(query)
    score = 0 if length < 20 else 0.06 if length < 100 else 0.12 if length < 300 else 0.16 if length < 800 else 0.20
    code, math = _CODE.search(query), _MATH.search(query)
    score += 0.25 if code and math else 0.2 if math else 0.175 if code else 0
    reason, multi = _REASON.search(query), _MULTI.search(query)
    score += 0.25 if reason and multi else 0.2 if multi else 0.15 if reason else 0
    items = query.count("?") + len(re.findall(r"^\s*(?:\d+[.)]|[-*])\s", query, re.M))
    score += 0.15 if items > 3 else 0.075 if items > 1 else 0
    if _CREATIVE.search(query):
        score += 0.105
    score = round(score, 3)
    if score < 0.15:
        return Complexity(score, "trivial", 512)
    if score < 0.30:
        return Complexity(score, "simple", 768)
    if score < 0.55:
        return Complexity(score, "moderate", 1024)
    return Complexity(score, "complex", 2048)
