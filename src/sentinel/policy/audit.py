"""Append-only audit log of every policy decision and its outcome."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sentinel.storage.db import Database


class AuditLog:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        *,
        task_id: str,
        tool: str,
        target: str,
        permission: str,
        decision: str,
        outcome: str,
    ) -> None:
        self._db.execute(
            "INSERT INTO audit (task_id, tool, target, permission, decision, outcome, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (task_id, tool, target, permission, decision, outcome, datetime.now(UTC).isoformat()),
        )

    def entries(self, task_id: str) -> list[dict[str, Any]]:
        return self._db.query("SELECT * FROM audit WHERE task_id = ? ORDER BY seq", (task_id,))
