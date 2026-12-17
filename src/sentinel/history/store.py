"""Persisted task and step history, plus a JSON-lines execution log per task."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.storage.db import Database


class TaskStatus(StrEnum):
    QUEUED = "queued"
    PLANNING = "planning"
    EXECUTING = "executing"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class TaskRecord(BaseModel):
    id: str
    instruction: str
    status: TaskStatus
    summary: str
    plan: str
    created_at: str
    updated_at: str


class StepRecord(BaseModel):
    task_id: str
    seq: int
    tool: str
    arguments: str
    decision: str
    ok: bool
    observation: str
    evidence_ids: list[str]
    created_at: str


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _same(text: str) -> str:
    return text


def readable(at: str, kind: str, data: dict[str, Any]) -> str:
    """One line of a task's readable log: local time, what happened, its evidence."""
    try:
        when = datetime.fromisoformat(at).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        when = at
    if kind == "step.finished" and "tool" in data:
        first = str(data.get("observation", "")).strip().splitlines()
        result = "ok" if data.get("ok") else "FAILED"
        ids: list[Any] = data.get("evidence_ids") or []
        ev = ", ".join(str(e) for e in ids)
        text = (
            f"step {data.get('seq', '?')}  {data.get('tool')} {data.get('arguments', '')}"
            f"  -> {result} [{data.get('decision', '')}]: {first[0][:200] if first else ''}"
            + (f"  (evidence: {ev})" if ev else "")
        )
    elif kind == "task.created":
        text = f"run created: {data.get('instruction', '')}"
    elif kind == "task.status":
        text = f"status {data.get('from', '')} -> {data.get('to', '')}"
    else:
        text = f"{kind}: {data.get('message', '')}".rstrip(": ")
    return f"{when}  {text}"


class HistoryStore:
    def __init__(
        self, db: Database, log_dir: Path, redact: Callable[[str], str] | None = None
    ) -> None:
        """``redact`` masks secrets in the task log files (``.jsonl`` and ``.log``)."""
        self._db = db
        self._log_dir = log_dir
        self._redact: Callable[[str], str] = redact or _same

    def create_task(self, task_id: str, instruction: str) -> TaskRecord:
        now = _now()
        self._db.execute(
            "INSERT INTO tasks (id, instruction, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (task_id, instruction, TaskStatus.QUEUED.value, now, now),
        )
        self.log(task_id, "task.created", {"instruction": instruction})
        return self.get(task_id)

    def update(
        self,
        task_id: str,
        *,
        status: TaskStatus | None = None,
        summary: str | None = None,
        plan: str | None = None,
    ) -> None:
        current = self.get(task_id)
        self._db.execute(
            "UPDATE tasks SET status = ?, summary = ?, plan = ?, updated_at = ? WHERE id = ?",
            (
                (status or current.status).value,
                current.summary if summary is None else summary,
                current.plan if plan is None else plan,
                _now(),
                task_id,
            ),
        )
        if status is not None and status is not current.status:
            self.log(task_id, "task.status", {"from": current.status, "to": status})

    def get(self, task_id: str) -> TaskRecord:
        rows = self._db.query("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if not rows:
            raise NotFoundError(f"No task '{task_id}'.")
        return TaskRecord.model_validate(rows[0])

    def list(self, limit: int = 20) -> list[TaskRecord]:
        rows = self._db.query("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,))
        return [TaskRecord.model_validate(r) for r in rows]

    def add_step(self, step: StepRecord) -> None:
        self._db.execute(
            "INSERT INTO steps (task_id, seq, tool, arguments, decision, ok, observation,"
            " evidence_ids, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                step.task_id,
                step.seq,
                step.tool,
                step.arguments,
                step.decision,
                int(step.ok),
                step.observation,
                json.dumps(step.evidence_ids),
                step.created_at,
            ),
        )
        self.log(step.task_id, "step.finished", step.model_dump(mode="json"))

    def steps(self, task_id: str) -> list[StepRecord]:
        rows = self._db.query("SELECT * FROM steps WHERE task_id = ? ORDER BY seq", (task_id,))
        for r in rows:
            r["evidence_ids"] = json.loads(r["evidence_ids"])
            r["ok"] = bool(r["ok"])
        return [StepRecord.model_validate(r) for r in rows]

    def mark_interrupted(self) -> list[str]:
        """Tasks left running by a crash become INTERRUPTED (blueprint 2.4)."""
        running = (TaskStatus.QUEUED.value, TaskStatus.PLANNING.value, TaskStatus.EXECUTING.value)
        rows = self._db.query(
            "SELECT id FROM tasks WHERE status IN (?, ?, ?)",
            running,
        )
        ids = [str(r["id"]) for r in rows]
        for task_id in ids:
            self.update(task_id, status=TaskStatus.INTERRUPTED)
        return ids

    def log(self, task_id: str, kind: str, data: dict[str, Any]) -> None:
        """One event in the task's machine log (``.jsonl``) and its readable log (``.log``,
        ADR-025), both in the project's ``logs`` folder."""
        self._log_dir.mkdir(parents=True, exist_ok=True)
        at = _now()
        line = self._redact(json.dumps({"at": at, "kind": kind, "data": data}, default=str))
        with (self._log_dir / f"{task_id}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        with (self._log_dir / f"{task_id}.log").open("a", encoding="utf-8") as fh:
            fh.write(self._redact(readable(at, kind, data)) + "\n")

    def read_log(self, task_id: str) -> list[dict[str, Any]]:
        path = self._log_dir / f"{task_id}.jsonl"
        if not path.exists():
            raise NotFoundError(f"No log for task '{task_id}'.")
        lines = path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]
