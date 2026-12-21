"""Findings: problems the agent reports, each citing evidence (CLAUDE.md rule 5)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.core.ids import new_id
from sentinel.storage.db import Database


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Verification(StrEnum):
    UNVERIFIED = "unverified"  # reported by the model, not yet checked
    VERIFIED = "verified"  # confirmed by a human or a deterministic re-check
    REJECTED = "rejected"  # a human decided it is not a real problem


class Finding(BaseModel):
    id: str
    task_id: str
    title: str
    severity: Severity
    description: str
    expected: str
    actual: str
    url: str
    evidence_ids: list[str]
    status: Verification
    status_note: str
    created_at: str


class FindingStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(
        self,
        *,
        task_id: str,
        title: str,
        severity: Severity,
        description: str,
        expected: str,
        actual: str,
        url: str,
        evidence_ids: list[str],
    ) -> Finding:
        finding = Finding(
            id=new_id("fd"),
            task_id=task_id,
            title=title,
            severity=severity,
            description=description,
            expected=expected,
            actual=actual,
            url=url,
            evidence_ids=evidence_ids,
            status=Verification.UNVERIFIED,
            status_note="",
            created_at=datetime.now(UTC).isoformat(),
        )
        self._db.execute(
            "INSERT INTO findings (id, task_id, title, severity, description, expected, actual,"
            " url, evidence_ids, status, status_note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                finding.id,
                task_id,
                title,
                severity.value,
                description,
                expected,
                actual,
                url,
                json.dumps(evidence_ids),
                finding.status.value,
                "",
                finding.created_at,
            ),
        )
        return finding

    def set_status(self, finding_id: str, status: Verification, note: str = "") -> Finding:
        self.get(finding_id)
        self._db.execute(
            "UPDATE findings SET status = ?, status_note = ? WHERE id = ?",
            (status.value, note, finding_id),
        )
        return self.get(finding_id)

    def get(self, finding_id: str) -> Finding:
        rows = self._db.query("SELECT * FROM findings WHERE id = ?", (finding_id,))
        if not rows:
            raise NotFoundError(f"No finding '{finding_id}'.")
        return self._load(rows[0])

    def list(self, task_id: str | None = None) -> list[Finding]:
        if task_id is None:
            rows = self._db.query("SELECT * FROM findings ORDER BY created_at")
        else:
            rows = self._db.query(
                "SELECT * FROM findings WHERE task_id = ? ORDER BY created_at", (task_id,)
            )
        return [self._load(r) for r in rows]

    @staticmethod
    def _load(row: dict[str, object]) -> Finding:
        row = {**row, "evidence_ids": json.loads(str(row["evidence_ids"]))}
        return Finding.model_validate(row)
