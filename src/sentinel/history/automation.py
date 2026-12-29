"""Runs of the person's own test framework (ADR-051), one record per run."""

from __future__ import annotations

from collections import Counter
from enum import StrEnum

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.storage.db import Database


class TestStatus(StrEnum):
    __test__ = False  # not a pytest class

    PASSED = "passed"
    FLAKY = "flaky"  # failed, then passed when the framework tried it again
    FAILED = "failed"  # a check did not hold
    BROKEN = "broken"  # the test could not get to its check, e.g. an element was not found
    SKIPPED = "skipped"


class FrameworkResult(BaseModel):
    """One test of a framework run, the same for every runner (blueprint 6.3)."""

    name: str  # "LoginTests.wrongPassword", plus the data row when there is one
    title: str  # the test's own description, or its name
    case_id: str = ""  # the framework's own test case ID
    status: TestStatus
    seconds: float = 0.0
    attempts: int = 1
    reason: str = ""  # first line of the error, or why it was skipped
    where: str = ""  # the test's own line: "LoginTests.java:59"


BAD = (TestStatus.FAILED, TestStatus.BROKEN)


class AutomationRun(BaseModel):
    task_id: str
    suite: str
    environment: str = ""
    site: str = ""
    roles: list[str] = []  # the saved logins the run was given
    no_login: list[str] = []  # accounts the framework knows that have no saved login
    command: str = ""
    exit_code: int | None = None
    stopped: str = ""
    seconds: float = 0.0
    created_at: str
    results: list[FrameworkResult] = []
    evidence_ids: list[str] = []
    own_reports: list[str] = []
    new_problems: list[str] = []  # tests that were fine in the run of this suite before
    fixed: list[str] = []
    compared: bool = False  # there was a run to compare with

    def count(self, *statuses: TestStatus) -> int:
        found = Counter(r.status for r in self.results)
        return sum(found[s] for s in statuses)

    @property
    def problems(self) -> list[FrameworkResult]:
        return [r for r in self.results if r.status in BAD]

    def compare(self, before: AutomationRun) -> None:
        was = {r.name: r.status for r in before.results}
        fine = (TestStatus.PASSED, TestStatus.FLAKY)
        self.compared = True
        self.new_problems = [r.name for r in self.problems if was.get(r.name) in fine]
        self.fixed = [r.name for r in self.results if r.status in fine and was.get(r.name) in BAD]


class AutomationStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, run: AutomationRun) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO automation_runs (task_id, suite, data, created_at)"
            " VALUES (?, ?, ?, ?)",
            (run.task_id, run.suite, run.model_dump_json(), run.created_at),
        )

    def runs(self, suite: str = "") -> list[AutomationRun]:
        """Oldest first."""
        rows = self._db.query(
            "SELECT data FROM automation_runs WHERE (? = '' OR suite = ?) ORDER BY created_at",
            (suite, suite),
        )
        return [AutomationRun.model_validate_json(str(r["data"])) for r in rows]

    def latest(self, suite: str = "") -> AutomationRun:
        runs = self.runs(suite)
        if not runs:
            raise NotFoundError("Your automation framework has not been run from here yet.")
        return runs[-1]
