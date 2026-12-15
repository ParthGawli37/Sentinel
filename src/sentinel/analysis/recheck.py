"""Compare a replay with the run it repeated: did the same problem happen again?

Deterministic: only the recorded observations are compared, no model is asked.
A problem is reproduced when either

- every problem signal of the original run (HTTP 4xx/5xx status, console errors,
  failed requests, dialog texts) shows up again in the replay, or
- a quoted fragment of what the tester saw ("actual") appears again in the replay.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel

from sentinel.history.store import StepRecord

_SIGNAL_PREFIXES = ("HTTP status:", "Console errors:", "Failed requests:", "Dialogs shown:")
_Q = "\"'\u201c\u201d\u2018\u2019"  # straight and curly quotes
_QUOTED = re.compile(f"[{_Q}]([^{_Q}]{{4,120}})[{_Q}]")
_ERROR_STATUS = re.compile(r"\b[45]\d\d\b")
_NUM = re.compile(r"\b(?:ev|task|fd)_[0-9a-f]+\b|:\d{2,5}\b")


class RecheckVerdict(StrEnum):
    REPRODUCED = "reproduced"
    NOT_REPRODUCED = "not reproduced"
    NOT_REPLAYABLE = "could not replay"


class RecheckResult(BaseModel):
    verdict: RecheckVerdict
    reason: str
    matched: list[str]


def _norm(text: str) -> str:
    return " ".join(_NUM.sub("", text).lower().split())


def signals(steps: Iterable[StepRecord]) -> set[str]:
    """Problem lines from observations, normalised (ports and IDs removed)."""
    out: set[str] = set()
    for s in steps:
        for line in s.observation.splitlines():
            line = line.strip()
            if not line.startswith(_SIGNAL_PREFIXES):
                continue
            head, _, rest = line.partition(":")
            for part in rest.split(" | "):
                if not part.strip():
                    continue
                if head == "HTTP status" and not _ERROR_STATUS.search(part):
                    continue  # only 4xx/5xx responses are problems
                out.add(_norm(f"{head}: {part}"))
    return out


def fragments(actual: str) -> list[str]:
    """Quoted text in "actual", or the whole of a short "actual"."""
    quoted = [m.group(1).strip() for m in _QUOTED.finditer(actual)]
    if quoted:
        return quoted
    plain = actual.strip()
    return [plain] if 4 <= len(plain) <= 80 else []


def compare(
    original: list[StepRecord], replayed: list[StepRecord], *, completed: bool, actual: str = ""
) -> RecheckResult:
    before = signals(original)
    after = signals(replayed)
    text_after = _norm(" ".join(s.observation for s in replayed))
    hits = [f for f in fragments(actual) if _norm(f) and _norm(f) in text_after]
    if before and before <= after:
        return RecheckResult(
            verdict=RecheckVerdict.REPRODUCED,
            reason=f"All {len(before)} problem signal(s) appeared again.",
            matched=sorted(before),
        )
    if hits:
        return RecheckResult(
            verdict=RecheckVerdict.REPRODUCED,
            reason="The text the tester saw appeared again.",
            matched=hits,
        )
    if not completed:
        return RecheckResult(
            verdict=RecheckVerdict.NOT_REPLAYABLE,
            reason="The recorded actions could not be repeated on the current page.",
            matched=[],
        )
    missing = sorted(before - after)
    reason = (
        f"{len(missing)} of {len(before)} problem signal(s) did not appear again."
        if before
        else "Nothing the original run saw (signals or quoted text) appeared again."
    )
    return RecheckResult(verdict=RecheckVerdict.NOT_REPRODUCED, reason=reason, matched=[])
