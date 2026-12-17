"""Recurring tasks for unattended (24/7) runs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.core.ids import new_id
from sentinel.storage.db import Database

MAX_FAILURES = 3  # consecutive failed runs before a schedule pauses itself


class Schedule(BaseModel):
    id: str
    instruction: str
    every_minutes: int
    grants: list[str]
    max_steps: int
    enabled: bool
    next_run: datetime
    last_task: str
    last_status: str
    failures: int
    created_at: str


class ScheduleStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(
        self,
        instruction: str,
        every_minutes: int,
        grants: list[str],
        max_steps: int,
        now: datetime,
    ) -> Schedule:
        sid = new_id("sch")
        self._db.execute(
            "INSERT INTO schedules (id, instruction, every_minutes, grants, max_steps, enabled,"
            " next_run, created_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            (
                sid,
                instruction,
                every_minutes,
                json.dumps(grants),
                max_steps,
                now.isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        return self.get(sid)

    def get(self, sid: str) -> Schedule:
        rows = self._db.query("SELECT * FROM schedules WHERE id = ?", (sid,))
        if not rows:
            raise NotFoundError(f"No schedule '{sid}'.")
        return self._load(rows[0])

    def list(self) -> list[Schedule]:
        return [
            self._load(r) for r in self._db.query("SELECT * FROM schedules ORDER BY created_at")
        ]

    def due(self, now: datetime) -> list[Schedule]:
        return [s for s in self.list() if s.enabled and s.next_run <= now]

    def set_enabled(self, sid: str, enabled: bool) -> Schedule:
        self.get(sid)
        self._db.execute(
            "UPDATE schedules SET enabled = ?, failures = 0 WHERE id = ?", (int(enabled), sid)
        )
        return self.get(sid)

    def remove(self, sid: str) -> None:
        self.get(sid)
        self._db.execute("DELETE FROM schedules WHERE id = ?", (sid,))

    def record_run(
        self, sid: str, *, task_id: str, status: str, ok: bool, now: datetime
    ) -> Schedule:
        s = self.get(sid)
        failures = 0 if ok else s.failures + 1
        enabled = s.enabled and failures < MAX_FAILURES
        self._db.execute(
            "UPDATE schedules SET next_run = ?, last_task = ?, last_status = ?, failures = ?,"
            " enabled = ? WHERE id = ?",
            (
                (now + timedelta(minutes=s.every_minutes)).isoformat(),
                task_id,
                status,
                failures,
                int(enabled),
                sid,
            ),
        )
        return self.get(sid)

    @staticmethod
    def _load(row: dict[str, object]) -> Schedule:
        return Schedule.model_validate(
            {
                **row,
                "grants": json.loads(str(row["grants"])),
                "enabled": bool(row["enabled"]),
                "next_run": datetime.fromisoformat(str(row["next_run"])),
            }
        )
