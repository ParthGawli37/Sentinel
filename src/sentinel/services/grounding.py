"""Checks on what a model says before it is kept or put in a document (ADR-052, ADR-053).

Deterministic: a note must be in the person's own words, and a sentence must rest on the
notes, records or web pages it names.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Sequence
from difflib import get_close_matches
from typing import Any, cast

WORD = re.compile(r"[^\W\d_][\w'-]*")
_NUMBER = re.compile(r"\d+(?:[.,:/-]\d+)*")
_SMALL = frozenset(
    {
        "the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "for", "by", "with", "is",
        "are", "be", "was", "were", "will", "must", "should", "can", "not", "no", "only", "it",
        "its", "this", "that", "these", "those", "as", "from", "before", "after", "when", "all",
        "any", "we", "they", "he", "she", "i", "you", "has", "have", "do", "does", "release",
        "test", "tests", "tested", "testing", "scope", "out", "approve", "approves", "approved",
        "approver", "tester",
    }
)  # fmt: skip
_AGREES = re.compile(
    r"^\W*(?:yes|yeah|yep|ya|ok(?:ay)?|right|correct|agreed?|sure|exactly|true|no|nope|only)\b",
    re.IGNORECASE,
)
_KNOWN_NAMES = {
    "QA", "UI", "UX", "API", "URL", "UAT", "PDF", "ID", "OK", "I", "Sentinel", "High",
    "Medium", "Low", "Critical", "Excel", "Word",
}  # fmt: skip
_CLAIMS = re.compile(
    r"\b(?:was|were|has|have|had)\s+(?:\w+\s+){0,2}(?:tested|passed|failed|verified|completed|"
    r"checked|fixed|found|approved|confirmed)\b|\b(?:passed|succeeded)\b",
    re.IGNORECASE,
)


def numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(text))


def words_of(text: str) -> list[str]:
    return [w for w in (m.lower() for m in WORD.findall(text)) if w not in _SMALL and len(w) > 1]


def shared(words: Sequence[str], source: str) -> int:
    """How many of the words the source has too, typing mistakes and endings allowed."""
    there = list(dict.fromkeys(words_of(source)))
    return sum(bool(get_close_matches(w, there, n=1, cutoff=0.72)) for w in words)


def carried_by(note: str, said: str, before: str = "") -> bool:
    """Is the note in the person's own words? ``before`` is Sentinel's line they answered:
    it counts only when they agreed or answered in a few words."""
    if numbers(note) - numbers(f"{said} {before}"):
        return False
    words = words_of(note)
    if not words:
        return bool(numbers(note))
    own = shared(words, said)
    if own * 2 >= len(words):
        return True
    answer = bool(_AGREES.match(said)) or len(said.split()) <= 6
    return answer and shared(words, f"{said} {before}") * 2 >= len(words)


def rests_on(sentence: str, cited: str, known: str, *, method: bool) -> bool:
    """May this sentence stand in a document? ``cited`` is the text it names as its basis,
    ``known`` everything the notes and records say."""
    if not sentence.strip() or len(sentence) > 400 or _CLAIMS.search(sentence):
        return False
    if numbers(sentence) - numbers(known):
        return False
    have = {w.lower() for w in WORD.findall(known)}
    for part in re.split(r"(?<=[.!?:])\s+", sentence):
        for name in WORD.findall(part)[1:]:
            if name[0].isupper() and name not in _KNOWN_NAMES and name.lower() not in have:
                return False
    return method or shared(words_of(sentence), cited) > 0


def read_json(raw: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if match:
        with contextlib.suppress(ValueError):
            got: Any = json.loads(match.group(0))
            if isinstance(got, dict):
                return cast(dict[str, Any], got)
    return {}


def items(body: dict[str, Any], key: str) -> list[dict[str, Any]]:
    got: Any = body.get(key)
    if not isinstance(got, list):
        return []
    return [cast(dict[str, Any], i) for i in cast(list[Any], got) if isinstance(i, dict)]
