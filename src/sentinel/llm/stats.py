"""Each model's usual speed and failure rate, measured on real calls (ADR-021).

Speed is the time to the first token of an answer (the whole answer for a model that
does not stream). The router waits for a model about as long as that model usually
takes, not a fixed time, before it also asks a backup.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from pydantic import BaseModel, Field

KEEP = 40  # latest timings kept per model
MIN_SAMPLES = 5  # fewer than this: use the default wait
MIN_WAIT = 2.0  # never hedge sooner than this
MAX_WAIT = 20.0  # nor later than this
LIVE_MIN = 10  # real-run answers needed before they count in the score
TIER_FLOORS = ((1, 85.0), (2, 70.0), (3, 50.0))  # score needed for each tier


class ModelSpeed(BaseModel):
    seconds: list[float] = Field(default_factory=list[float])  # latest first-token times
    ok: int = 0
    failed: int = 0
    exam: float | None = None  # skills test score, 0-100 (llm/exam.py)
    exam_at: str = ""
    exam_seconds: float | None = None  # its time per answer in the skills test
    good: int = 0  # answers in real runs that were usable (valid tool calls)
    bad: int = 0  # answers that were not (unknown tool, broken JSON, no tool call)
    # Token use (ADR-023). "Wasted" = answers paid for but not used: requests stopped
    # because another model answered first, and finished answers that lost the race.
    tokens_in: int = 0
    tokens_out: int = 0
    wasted_calls: int = 0
    wasted_in: int = 0
    wasted_out: int = 0
    estimated: bool = False  # some counts come from text length, not the provider

    def score(self) -> float | None:
        """Skill score 0-100: the skills test, adjusted by how usable its answers in
        real runs were (once there are enough of them)."""
        live = self.good + self.bad
        live_score = 100.0 * self.good / live if live >= LIVE_MIN else None
        if self.exam is None:
            return live_score
        if live_score is None:
            return self.exam
        return round(0.7 * self.exam + 0.3 * live_score, 1)

    def tier(self) -> int | None:
        """1 (best) to 4, from the score; None while there is no score."""
        score = self.score()
        if score is None:
            return None
        return next((t for t, floor in TIER_FLOORS if score >= floor), 4)

    def pace(self) -> float | None:
        """Seconds for a short answer: as tested, or longer when it has become slower to
        start since. None until it was tested."""
        if self.exam_seconds is None:
            return None
        live = self.percentile(0.5) if len(self.seconds) >= MIN_SAMPLES else None
        return max(self.exam_seconds, live or 0.0)

    def percentile(self, q: float) -> float | None:
        if not self.seconds:
            return None
        ordered = sorted(self.seconds)
        return ordered[min(len(ordered) - 1, int(q * len(ordered)))]

    @property
    def fail_rate(self) -> float:
        total = self.ok + self.failed
        return self.failed / total if total else 0.0


class ModelStats:
    """Thread-safe; saved to ``path`` (JSON) when given."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._lock = threading.Lock()
        self.testing = threading.Lock()  # held while models take the skills test
        self._data: dict[str, ModelSpeed] = {}
        if path is not None and path.exists():
            try:
                raw = json.loads(path.read_text("utf-8"))
                self._data = {k: ModelSpeed.model_validate(v) for k, v in raw.items()}
            except (ValueError, OSError):
                self._data = {}

    def speed(self, route: str) -> ModelSpeed:
        with self._lock:
            return self._data.get(route, ModelSpeed()).model_copy(deep=True)

    def record(self, route: str, seconds: float) -> None:
        with self._lock:
            s = self._data.setdefault(route, ModelSpeed())
            s.seconds = [*s.seconds, round(seconds, 3)][-KEEP:]
            s.ok += 1
            self._save()

    def fail(self, route: str) -> None:
        with self._lock:
            self._data.setdefault(route, ModelSpeed()).failed += 1
            self._save()

    def record_exam(
        self, route: str, score: float, when: str, seconds: float | None = None
    ) -> None:
        """A test is a fresh start: how slow or unreliable it was before counts no more,
        so a model that had a bad week gets its place back (ADR-054)."""
        with self._lock:
            s = self._data.setdefault(route, ModelSpeed())
            s.exam, s.exam_at, s.exam_seconds = round(score, 1), when, seconds
            s.seconds, s.ok, s.failed = [], 0, 0
            self._save()

    def record_quality(self, route: str, good: bool) -> None:
        with self._lock:
            s = self._data.setdefault(route, ModelSpeed())
            if good:
                s.good += 1
            else:
                s.bad += 1
            self._save()

    def record_usage(
        self, route: str, input_tokens: int, output_tokens: int, *, wasted: bool,
        estimated: bool = False,
    ) -> None:  # fmt: skip
        """Count the tokens one request used; ``wasted`` when its answer was not used."""
        with self._lock:
            s = self._data.setdefault(route, ModelSpeed())
            s.tokens_in += input_tokens
            s.tokens_out += output_tokens
            if wasted:
                s.wasted_calls += 1
                s.wasted_in += input_tokens
                s.wasted_out += output_tokens
            s.estimated = s.estimated or estimated
            self._save()

    def wait_for(self, route: str, default: float) -> float:
        """How long to wait for this model's first token before asking a backup too:
        a bit more than its usual slow answer (p90 x 1.5)."""
        s = self.speed(route)
        p90 = s.percentile(0.9)
        if p90 is None or len(s.seconds) < MIN_SAMPLES:
            # Not used much yet: its skills test says how long an answer takes (ADR-054).
            return max(default, min(MAX_WAIT, (s.exam_seconds or 0.0) * 1.5))
        return max(MIN_WAIT, min(MAX_WAIT, p90 * 1.5))

    def _save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            data = {k: v.model_dump() for k, v in self._data.items()}
            self._path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError:
            pass  # timings are a nicety; never fail a run over them
