"""Test cases, their runs and chat messages: the records behind the QA workflow.

A test case is written by the agent in the Design stage as a draft; only an approved
case is executed. Every execution is a normal task (with steps and evidence) linked
to the case by a ``CaseRun``. Runs started together share a ``batch`` id.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from sentinel.core.errors import NotFoundError
from sentinel.core.ids import new_id
from sentinel.storage.db import Database


class Priority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class CaseStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    RETIRED = "retired"


class RunStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"  # could not be carried out (e.g. page down, step impossible)
    ERROR = "error"  # the run itself broke (model error, cancelled)


class Recheck(StrEnum):
    NONE = ""
    REPRODUCED = "reproduced"
    NOT_REPRODUCED = "not reproduced"
    NOT_REPLAYABLE = "could not replay"


def _now() -> str:
    return datetime.now(UTC).isoformat()


class TestCase(BaseModel):
    __test__ = False  # not a pytest class

    id: str
    seq: int
    title: str
    area: str
    scenario: str = ""  # the test scenario this case belongs to
    priority: Priority
    preconditions: str = ""
    steps: list[str] = Field(default_factory=list[str])
    expected: str
    data: str = ""
    status: CaseStatus
    source_task: str = ""
    ref: str = ""  # where an imported case came from (JSON: file, sheet, row, its own ID)
    role: str = ""  # the saved role login it runs as (ADR-033); "" = the site's login
    created_at: str
    updated_at: str

    def as_instruction(self) -> str:
        steps = "\n".join(f"  {i}. {s}" for i, s in enumerate(self.steps, 1))
        lines = [f"Execute test case {self.id}: {self.title}"]
        if self.preconditions:
            lines.append(f"Preconditions: {self.preconditions}")
        lines += [f"Steps:\n{steps}", f"Expected result: {self.expected}"]
        if self.data:
            lines.append(f"Test data: {self.data}")
        return "\n".join(lines)


class CaseRun(BaseModel):
    id: str
    batch: str
    case_id: str
    task_id: str
    status: RunStatus
    actual: str
    evidence_ids: list[str]
    recheck: Recheck = Recheck.NONE
    recheck_task: str = ""
    created_at: str


class ChatMessage(BaseModel):
    seq: int
    session: str
    role: str  # "user" or "sentinel"
    text: str
    created_at: str


class CaseStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    # -- test cases -------------------------------------------------------------
    def add(
        self,
        *,
        title: str,
        area: str,
        priority: Priority,
        steps: list[str],
        expected: str,
        preconditions: str = "",
        data: str = "",
        source_task: str = "",
        scenario: str = "",
        ref: str = "",
        status: CaseStatus = CaseStatus.DRAFT,
        role: str = "",
    ) -> TestCase:
        rows = self._db.query("SELECT COALESCE(MAX(seq), 0) AS n FROM test_cases")
        seq = int(rows[0]["n"]) + 1
        now = _now()
        case = TestCase(
            id=f"TC-{seq:02d}",
            seq=seq,
            title=title,
            area=area,
            scenario=scenario,
            priority=priority,
            preconditions=preconditions,
            steps=steps,
            expected=expected,
            data=data,
            status=status,
            source_task=source_task,
            ref=ref,
            role=role,
            created_at=now,
            updated_at=now,
        )
        self._db.execute(
            "INSERT INTO test_cases (id, seq, title, area, scenario, priority, preconditions,"
            " steps, expected, data, status, source_task, ref, role, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                case.id, seq, title, area, scenario, priority.value, preconditions,
                json.dumps(steps), expected, data, case.status.value, source_task, ref,
                role, now, now,
            ),
        )  # fmt: skip
        return case

    def get(self, case_id: str) -> TestCase:
        rows = self._db.query("SELECT * FROM test_cases WHERE id = ?", (case_id.upper(),))
        if not rows:
            raise NotFoundError(f"No test case {case_id}. See `sentinel cases list`.")
        return self._case(rows[0])

    def list(self, status: CaseStatus | None = None, area: str = "") -> list[TestCase]:
        rows = self._db.query("SELECT * FROM test_cases ORDER BY seq")
        cases = [self._case(r) for r in rows]
        if status is not None:
            cases = [c for c in cases if c.status is status]
        if area:
            cases = [c for c in cases if area.lower() in c.area.lower()]
        return cases

    def set_status(self, case_id: str, status: CaseStatus) -> TestCase:
        case = self.get(case_id)
        self._db.execute(
            "UPDATE test_cases SET status = ?, updated_at = ? WHERE id = ?",
            (status.value, _now(), case.id),
        )
        return self.get(case.id)

    def update(self, case_id: str, **fields: object) -> TestCase:
        """Edit a case. Allowed: title, priority, preconditions, steps, expected, data, area,
        role."""
        case = self.get(case_id)
        allowed = {
            "title", "priority", "preconditions", "steps", "expected", "data", "area", "role",
        }  # fmt: skip
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"cannot edit {', '.join(sorted(unknown))}")
        merged = case.model_copy(update=fields)
        merged = TestCase.model_validate(merged.model_dump())
        self._db.execute(
            "UPDATE test_cases SET title = ?, area = ?, priority = ?, preconditions = ?,"
            " steps = ?, expected = ?, data = ?, role = ?, updated_at = ? WHERE id = ?",
            (
                merged.title, merged.area, merged.priority.value, merged.preconditions,
                json.dumps(merged.steps), merged.expected, merged.data, merged.role, _now(),
                case.id,
            ),
        )  # fmt: skip
        return self.get(case.id)

    @staticmethod
    def _case(row: dict[str, object]) -> TestCase:
        return TestCase.model_validate({**row, "steps": json.loads(str(row["steps"]))})

    # -- runs -------------------------------------------------------------------
    def add_run(
        self,
        *,
        batch: str,
        case_id: str,
        task_id: str,
        status: RunStatus,
        actual: str,
        evidence_ids: list[str],
    ) -> CaseRun:
        run = CaseRun(
            id=new_id("cr"),
            batch=batch,
            case_id=case_id,
            task_id=task_id,
            status=status,
            actual=actual,
            evidence_ids=evidence_ids,
            created_at=_now(),
        )
        self._db.execute(
            "INSERT INTO case_runs (id, batch, case_id, task_id, status, actual, evidence_ids,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run.id, batch, case_id, task_id, status.value, actual,
                json.dumps(evidence_ids), run.created_at,
            ),
        )  # fmt: skip
        return run

    def set_recheck(self, run_id: str, result: Recheck, recheck_task: str) -> None:
        self._db.execute(
            "UPDATE case_runs SET recheck = ?, recheck_task = ? WHERE id = ?",
            (result.value, recheck_task, run_id),
        )

    def runs(self, *, batch: str = "", case_id: str = "") -> list[CaseRun]:
        rows = self._db.query("SELECT * FROM case_runs ORDER BY created_at")
        out = [self._run(r) for r in rows]
        if batch:
            out = [r for r in out if r.batch == batch]
        if case_id:
            out = [r for r in out if r.case_id == case_id.upper()]
        return out

    def batches(self) -> list[str]:
        rows = self._db.query(
            "SELECT batch, MIN(created_at) AS t FROM case_runs GROUP BY batch ORDER BY t"
        )
        return [str(r["batch"]) for r in rows]

    @staticmethod
    def _run(row: dict[str, object]) -> CaseRun:
        return CaseRun.model_validate({**row, "evidence_ids": json.loads(str(row["evidence_ids"]))})

    # -- chat -------------------------------------------------------------------
    def add_message(self, session: str, role: str, text: str) -> None:
        self._db.execute(
            "INSERT INTO chat_messages (session, role, text, created_at) VALUES (?, ?, ?, ?)",
            (session, role, text, _now()),
        )

    def messages(self, session: str, limit: int = 30) -> list[ChatMessage]:
        rows = self._db.query(
            "SELECT * FROM chat_messages WHERE session = ? ORDER BY seq DESC LIMIT ?",
            (session, limit),
        )
        return [ChatMessage.model_validate(r) for r in reversed(rows)]

    def earlier(self, session: str, skip: int, limit: int = 30) -> list[ChatMessage]:
        """What the person said in this chat before its newest ``skip`` messages."""
        rows = self._db.query(
            "SELECT * FROM chat_messages WHERE session = ? AND role = 'user' AND seq NOT IN"
            " (SELECT seq FROM chat_messages WHERE session = ? ORDER BY seq DESC LIMIT ?)"
            " ORDER BY seq DESC LIMIT ?",
            (session, session, skip, limit),
        )
        return [ChatMessage.model_validate(r) for r in reversed(rows)]

    def other_chats(self, session: str, limit: int = 20) -> list[ChatMessage]:
        """The newest messages of the chats before this one."""
        rows = self._db.query(
            "SELECT * FROM chat_messages WHERE session != ? ORDER BY seq DESC LIMIT ?",
            (session, limit),
        )
        return [ChatMessage.model_validate(r) for r in reversed(rows)]

    def said(self, limit: int = 200) -> list[ChatMessage]:
        """The person's newest messages about this project, in any chat."""
        rows = self._db.query(
            "SELECT * FROM chat_messages WHERE role = 'user' ORDER BY seq DESC LIMIT ?", (limit,)
        )
        return [ChatMessage.model_validate(r) for r in reversed(rows)]

    def last_session(self) -> str:
        rows = self._db.query("SELECT session FROM chat_messages ORDER BY seq DESC LIMIT 1")
        return str(rows[0]["session"]) if rows else ""
