"""Does a message need the powerful model, or is the fast one enough? (ADR-054)

Decided by code, at no cost: asking a model first would make every reply slower.
"""

from __future__ import annotations

import re

LONG = 120  # words

_HARD = re.compile(
    r"\banaly[sz](?:e|is|ing)\b|\bcompar(?:e|ison|ing)\b|\bstrateg(?:y|ies|ic)\b|"
    r"\bprioriti[sz]\w*|\btrade-?\s?offs?\b|\bpros\s+and\s+cons\b|\broot\s+cause\b|"
    r"\brisk\s+(?:analysis|assessment)\b|\b(?:evaluate|assess|critique)\b|"
    r"\bin\s+(?:full\s+|more\s+|great\s+)?(?:detail|depth)\b|\b(?:deeply|thoroughly)\b|"
    r"\bthink\s+(?:hard|carefully|deeply|it\s+through)\b|"
    r"\b(?:challenge|review|check)\s+my\s+(?:\w+\s+)?(?:plan|idea|thinking|approach|reasoning)\b",
    re.IGNORECASE,
)


def demanding(text: str) -> bool:
    return bool(_HARD.search(text)) or len(text.split()) > LONG
