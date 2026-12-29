"""Choosing the models by itself: which ones to try, and which one gets which work (ADR-054).

No model ID is written here (ADR-005). A provider's own list is narrowed by what the names
say (size, "flash", "embed"...); then the skills test and real runs decide (llm/exam.py,
llm/stats.py). The names only count until the first test is done.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

STRONGEST = 3  # of each provider, how many of its largest models are tried
QUICKEST = 3  # and how many of its quickest
MIDDLE = (60.0, 250.0)  # and the quickest of this size: able, for many steps in a row
LIGHT = 20.0  # billions at work on each word; more is slow for steps
MIN_SIZE = 20.0  # billions; smaller ones rarely follow Sentinel's formats
TOO_SLOW = 20.0  # seconds for one short answer
MAX_FAILS = 0.3  # share of requests that failed or stayed silent
ENOUGH_CALLS = 10  # requests before that share says something
SPARES = 4

# Models that do not hold a conversation, by the words providers use for them.
_NOT_CHAT = re.compile(
    r"embed|rerank|reward|retriev|guard|safety|safeguard|moderat|topic-control|pii|detector|"
    r"decider|translat|calibrat|clip\b|vlm-|ocr|parse|whisper|speech|tts|asr|audio|voice|image|"
    r"video|diffusion|starcoder|cosmos|riva|compound",
    re.IGNORECASE,
)
_TOTAL = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)([bt])(?![a-z0-9])", re.IGNORECASE)
_ACTIVE = re.compile(r"(?<![a-z0-9])a(\d+(?:\.\d+)?)b(?![a-z0-9])", re.IGNORECASE)
_WORDS = (  # word in the name -> (size, share that works at once), when no size is given
    (re.compile(r"nano|tiny|lite", re.IGNORECASE), (10.0, 5.0)),
    (re.compile(r"flash|mini|small|fast|instant|lightning|turbo", re.IGNORECASE), (30.0, 15.0)),
    (re.compile(r"ultra|large|pro\b|max\b", re.IGNORECASE), (400.0, 60.0)),
)
_UNKNOWN = (120.0, 40.0)


class Candidate(BaseModel):
    """One model as the choice sees it. ``tier`` and ``seconds`` are measured."""

    spec: str
    tier: int | None = None
    seconds: float | None = None  # one short answer
    fail_rate: float = 0.0
    calls: int = 0

    @property
    def size(self) -> float:
        return _size(self.spec)[0]

    @property
    def weight(self) -> float:
        """What works on each word: the best guess at speed from a name alone."""
        return _size(self.spec)[1]

    @property
    def troubled(self) -> bool:
        slow = self.seconds is not None and self.seconds > TOO_SLOW
        return slow or (self.calls >= ENOUGH_CALLS and self.fail_rate > MAX_FAILS)

    @property
    def standing(self) -> int:
        """0 tested and good, 1 not tested yet, 2 tested but weak, slow or unreliable."""
        if self.tier is None:
            return 2 if self.troubled else 1
        return 2 if self.troubled or self.tier > 2 else 0


def _size(spec: str) -> tuple[float, float]:
    name = spec.rsplit("/", 1)[-1]
    active = _ACTIVE.search(name)
    total = _TOTAL.search(_ACTIVE.sub("", name))
    if total:
        size = float(total[1]) * (1000 if total[2].lower() == "t" else 1)
        return size, float(active[1]) if active else size
    return next((guess for word, guess in _WORDS if word.search(name)), _UNKNOWN)


def shortlist(provider: str, models: list[str]) -> list[str]:
    """The few models of a provider worth testing: its largest, its quickest
    and one in between."""
    found = [Candidate(spec=f"{provider}:{m}") for m in models if not _NOT_CHAT.search(m)]
    found = [c for c in found if c.size >= MIN_SIZE] or found
    strong = sorted(found, key=lambda c: (-c.size, c.weight))[:STRONGEST]
    quick = sorted(found, key=lambda c: (c.weight, -c.size))[:QUICKEST]
    middle = [c for c in found if MIDDLE[0] <= c.size <= MIDDLE[1]]
    middle = sorted(middle, key=lambda c: (c.weight, -c.size))[:1]
    return list(dict.fromkeys(c.spec for c in [*strong, *middle, *quick]))


def pick(found: list[Candidate], saved: dict[str, list[str]]) -> dict[str, list[str]]:
    """The model for each kind of work. Untested models are chosen by name, after the ones
    the person had already ``saved`` for that work."""
    if not found:
        return {}

    def mine(role: str, c: Candidate) -> bool:
        return c.tier is not None or c.spec not in saved.get(role, [])[:1]

    def secs(c: Candidate) -> float:
        return c.seconds if c.seconds is not None else TOO_SLOW

    def tier(c: Candidate) -> int:
        return c.tier or 9

    # Demanding work: the best tier, and of those the largest model.
    strong = min(found, key=lambda c: (c.standing, mine("planner", c), tier(c), -c.size, secs(c)))
    # Steps in the browser: just as able, but there are many of them, so the quicker one.
    # A small model passes a short test and still loses its way in a long run: only if needed.
    steps = min(
        found,
        key=lambda c: (
            c.standing, mine("actor", c), tier(c), c.size < MIDDLE[0], secs(c),
            c.weight > LIGHT, -c.size,
        ),
    )  # fmt: skip
    # Quick replies: good enough is enough, the quickest wins.
    quick = min(found, key=lambda c: (c.standing, mine("chat", c), secs(c), c.weight))
    chosen = {"planner": [strong.spec], "actor": [steps.spec], "chat": [quick.spec]}
    used = {strong.spec, steps.spec, quick.spec}
    rest = sorted(
        (c for c in found if c.spec not in used), key=lambda c: (c.standing, tier(c), secs(c))
    )
    chosen["backup"] = [c.spec for c in rest[:SPARES]]
    return chosen
