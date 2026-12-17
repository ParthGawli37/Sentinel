"""Test suites: a locked, ordered copy of approved test cases (ADR-020).

A suite keeps its own copy of every case, so editing or re-designing cases later does
not change it; a new version is a new suite. The order is fixed when it is saved:
module (in the app's navigation order), then scenario, then case. A suite runs whole,
for some modules, or for some cases, and every run is recorded against the suite.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.history.cases import TestCase
from sentinel.storage.db import Database

_CASE_ID = re.compile(r"\bTC-\d+\b", re.IGNORECASE)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _matches(text: str, want: str) -> bool:
    a, b = text.strip().lower(), want.strip().lower()
    return bool(a and b) and (a == b or b in a or a in b)


def ordered(cases: list[TestCase], modules: list[str]) -> list[TestCase]:
    """Module in ``modules`` order (others after, as first seen), then scenario as first
    seen, then case number. Imported files keep their own order this way."""
    seen_area: dict[str, int] = {}
    seen_scenario: dict[tuple[str, str], int] = {}
    for case in sorted(cases, key=lambda c: c.seq):
        area = case.area.strip().lower()
        seen_area.setdefault(area, len(seen_area))
        seen_scenario.setdefault((area, case.scenario.strip().lower()), len(seen_scenario))

    def rank(area: str) -> int:
        return next((i for i, m in enumerate(modules) if _matches(m, area)), len(modules))

    return sorted(
        cases,
        key=lambda c: (
            rank(c.area),
            seen_area[c.area.strip().lower()],
            seen_scenario[(c.area.strip().lower(), c.scenario.strip().lower())],
            c.seq,
        ),
    )


class Suite(BaseModel):
    name: str
    created_at: str
    cases: list[TestCase]

    def modules(self) -> list[str]:
        out: list[str] = []
        for case in self.cases:
            if case.area and case.area not in out:
                out.append(case.area)
        return out

    def select(self, scope: str = "") -> list[TestCase]:
        """Every case, or the named cases (TC-07) and modules (PIM, Leave), in suite order."""
        ids = {i.upper() for i in _CASE_ID.findall(scope)}
        names = [n.strip() for n in _CASE_ID.sub(" ", scope).split(",") if n.strip()]
        if not ids and not names:
            return list(self.cases)
        missing = ids - {c.id for c in self.cases}
        if missing:
            raise NotFoundError(f"Not in suite {self.name}: {', '.join(sorted(missing))}.")
        for name in names:
            if not any(_matches(c.area, name) or _matches(c.scenario, name) for c in self.cases):
                known = ", ".join(self.modules()) or "none"
                raise NotFoundError(f"No module {name} in suite {self.name}. Modules: {known}.")
        return [
            c
            for c in self.cases
            if c.id in ids or any(_matches(c.area, n) or _matches(c.scenario, n) for n in names)
        ]


class SuiteRun(BaseModel):
    batch: str
    suite: str
    scope: str
    created_at: str


class SuiteStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, name: str, cases: list[TestCase]) -> Suite:
        name = " ".join(name.strip().strip('"').strip("'").split())
        if not name:
            raise ConfigError('Give the suite a name, e.g. /suite save "Release 1.4".')
        if not cases:
            raise NotFoundError("No approved test cases to lock. Approve cases first.")
        if self._find(name) is not None:
            raise ConfigError(
                f"Suite {name} already exists and stays locked. Save a new version, "
                f'e.g. /suite save "{name} v2".'
            )
        suite = Suite(name=name, created_at=_now(), cases=cases)
        self._db.execute(
            "INSERT INTO suites (name, key, cases, created_at) VALUES (?, ?, ?, ?)",
            (
                name,
                name.lower(),
                json.dumps([c.model_dump(mode="json") for c in cases]),
                suite.created_at,
            ),
        )
        return suite

    def list(self) -> list[Suite]:
        rows = self._db.query("SELECT * FROM suites ORDER BY created_at")
        return [self._suite(r) for r in rows]

    def get(self, name: str) -> Suite:
        suite = self._find(name)
        if suite is None:
            known = ", ".join(s.name for s in self.list()) or "none yet"
            raise NotFoundError(f"No suite {name.strip()}. Suites: {known}.")
        return suite

    def split(self, text: str) -> tuple[Suite, str]:
        """``'"Release 1.4" PIM'`` or ``'Release 1.4 TC-07'`` -> (the suite, the rest)."""
        text = text.strip()
        quoted = re.match(r"""^(["'])(.+?)\1\s*(.*)$""", text)
        if quoted:
            return self.get(quoted.group(2)), quoted.group(3).strip()
        low = text.lower()
        names = sorted((s.name for s in self.list()), key=len, reverse=True)
        for name in names:
            n = name.lower()
            if low == n or low.startswith(n + " "):
                return self.get(name), text[len(name) :].strip()
        suites = self.list()
        if not text and suites:
            return suites[-1], ""  # no name: the newest suite
        return self.get(text), ""

    def delete(self, name: str) -> None:
        suite = self.get(name)
        self._db.execute("DELETE FROM suites WHERE key = ?", (suite.name.lower(),))

    def add_run(self, batch: str, suite: str, scope: str) -> SuiteRun:
        run = SuiteRun(batch=batch, suite=suite, scope=scope, created_at=_now())
        self._db.execute(
            "INSERT INTO suite_runs (batch, suite, scope, created_at) VALUES (?, ?, ?, ?)",
            (batch, suite, scope, run.created_at),
        )
        return run

    def runs(self, suite: str = "") -> list[SuiteRun]:
        rows = self._db.query("SELECT * FROM suite_runs ORDER BY created_at")
        out = [SuiteRun.model_validate(r) for r in rows]
        return [r for r in out if not suite or r.suite.lower() == suite.lower()]

    def _find(self, name: str) -> Suite | None:
        key = " ".join(name.strip().strip('"').strip("'").split()).lower()
        rows = self._db.query("SELECT * FROM suites WHERE key = ?", (key,))
        return self._suite(rows[0]) if rows else None

    @staticmethod
    def _suite(row: dict[str, object]) -> Suite:
        cases = [TestCase.model_validate(c) for c in json.loads(str(row["cases"]))]
        return Suite(name=str(row["name"]), created_at=str(row["created_at"]), cases=cases)
