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


class ModelSpeed(BaseModel):
    seconds: list[float] = Field(default_factory=list[float])  # latest first-token times
    ok: int = 0
    failed: int = 0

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

    def wait_for(self, route: str, default: float) -> float:
        """How long to wait for this model's first token before asking a backup too:
        a bit more than its usual slow answer (p90 x 1.5)."""
        s = self.speed(route)
        p90 = s.percentile(0.9)
        if p90 is None or len(s.seconds) < MIN_SAMPLES:
            return default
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
