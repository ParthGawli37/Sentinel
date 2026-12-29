"""Rules for a bug list a person can read (ADR-044): short codes, the same bug kept as
one, and a severity that means something. Deterministic: no model is asked."""

from __future__ import annotations

import re
from enum import StrEnum
from urllib.parse import urlsplit


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


SEVERITY_RULE = (
    "critical: nobody can use the app or a main part of it, or data is lost, wrong or shown to "
    "the wrong person. high: a main job cannot be done and there is no way round. medium: "
    "something works wrongly but there is a way round, or a side feature is broken. low: only "
    "looks or wording (typo, alignment, colour, overlap). Most bugs are medium or low; use "
    "high only when you can name the job that is blocked."
)

_LOOKS = re.compile(
    r"\b(typos?|spelling|misspel\w*|grammar|wording|capitali[sz]\w*|misalign\w*|alignment|"
    r"spacing|padding|fonts?|colou?rs?|favicon|overlap\w*|cut[ -]?off|truncated)\b",
    re.IGNORECASE,
)
_SERIOUS = re.compile(
    r"\b(crash\w*|5\d\d|cannot|can(?:'|\u2019)?t|unable|blocked|fail\w*|errors?|lost|"
    r"blank page|unreadable|unusable)\b",
    re.IGNORECASE,
)
_CRASH = re.compile(r"\b(crash(?:es|ed)?|(?:http|status|error)\W{0,3}5\d\d)\b", re.IGNORECASE)

_CODE = re.compile(r"^\W*bug[\s_#-]*0*(\d{1,6})\W*$", re.IGNORECASE)
_NEGATIVE = re.compile(r"\b(no|not|never|without|missing|cannot|\w+n['\u2019]t)\b")
_WORD = re.compile(r"[a-z0-9]+")
_FILLER = frozenset(
    re.findall(
        r"\w+",
        "a an the is are was were be been it its this that and or of on in at to for from by "
        "with when while after if as do does did has have any all some page screen show shown "
        "display displayed appear appears click clicked clicking user",
    )
)
_ID_PART = re.compile(r"^(?:\d+|[0-9a-f]{8,}(?:-[0-9a-f]{4,})*)$", re.IGNORECASE)


def bug_code(number: int) -> str:
    return f"BUG-{number:02d}"


def bug_number(text: str) -> int | None:
    """The number in "BUG-03", "bug 3" or "bug-3", else None."""
    m = _CODE.match(text)
    return int(m.group(1)) if m else None


def rated(given: Severity, title: str, actual: str = "") -> Severity:
    """The model's severity, corrected where the words leave no doubt: only looks or
    wording is Low, and a crash or a server error is never Low."""
    if given is Severity.LOW:
        return Severity.MEDIUM if _CRASH.search(f"{title} {actual}") else given
    if given is not Severity.CRITICAL and _LOOKS.search(title) and not _SERIOUS.search(title):
        return Severity.LOW
    return given


def _page(url: str) -> str:
    """Host and path, with record numbers in the path left out."""
    parts = urlsplit(url)
    path = [("#" if _ID_PART.match(p) else p.lower()) for p in parts.path.split("/") if p]
    route = parts.fragment.split("?")[0] if parts.fragment.startswith(("/", "!")) else ""
    return "/".join([parts.netloc.lower(), *path, route]).rstrip("/")


def _stem(word: str) -> str:
    for end in ("ing", "ed", "es", "s"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            word = word[: -len(end)]
            break
    return word.rstrip("e")


def _words(title: str) -> tuple[bool, frozenset[str]]:
    """Whether a title says something is absent, and the words that carry its meaning."""
    low = title.lower()
    rest = _NEGATIVE.sub(" ", low)
    words = frozenset(_stem(w) for w in _WORD.findall(rest) if w not in _FILLER)
    return bool(_NEGATIVE.search(low)), words


def same_bug(title: str, url: str, other_title: str, other_url: str) -> bool:
    """The same problem written down again: same page, and one title says nothing the
    other does not. One word swapped for another ("Email field" / "Phone field") is a
    different bug, so when in doubt both stay."""
    if _page(url) != _page(other_url):
        return False
    (absent, one), (other_absent, two) = _words(title), _words(other_title)
    if absent != other_absent or not one or not two:
        return False
    return one == two or (min(len(one), len(two)) >= 3 and (one < two or two < one))
