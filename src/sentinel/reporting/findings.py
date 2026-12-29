"""Findings: problems the agent reports, each citing evidence (CLAUDE.md rule 5).

Every record is kept as it was made. Records of the same bug share one code (ADR-044)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.core.ids import new_id
from sentinel.reporting.bugs import Severity, bug_code, bug_number, rated, same_bug
from sentinel.storage.db import Database

__all__ = ["Finding", "FindingStore", "Severity", "Verification"]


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
    number: int = 0
    same_as: str = ""  # the first record of the same bug ("" = this is it)
    seen: int = 1  # how often it was recorded (filled by ``bugs``)

    @property
    def code(self) -> str:
        """What a person reads and types: BUG-01 (ADR-044)."""
        return bug_code(self.number)


class FindingStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._number_old()

    def _number_old(self) -> None:
        """Codes for bugs recorded before there were codes, in the order found."""
        rows = self._db.query("SELECT * FROM findings WHERE number = 0 ORDER BY created_at")
        for f in (self._load(r) for r in rows):
            number, same_as = self._place(f.title, f.url)
            self._db.execute(
                "UPDATE findings SET number = ?, same_as = ?, severity = ? WHERE id = ?",
                (number, same_as, rated(f.severity, f.title, f.actual).value, f.id),
            )

    def _place(self, title: str, url: str) -> tuple[int, str]:
        """The number of a new record: that of the same bug seen before, or the next."""
        known = [f for f in self.list() if f.number]
        for f in known:
            if same_bug(title, url, f.title, f.url):
                first = self.get(f.same_as or f.id)
                return first.number, first.id
        return max((f.number for f in known), default=0) + 1, ""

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
        severity = rated(severity, title, actual)
        number, same_as = self._place(title, url)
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
            number=number,
            same_as=same_as,
        )
        self._db.execute(
            "INSERT INTO findings (id, task_id, title, severity, description, expected, actual,"
            " url, evidence_ids, status, status_note, created_at, number, same_as)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                number,
                same_as,
            ),
        )
        return finding

    def _update(self, finding_id: str, **values: str) -> Finding:
        """Change a bug: every record of it, because a status is for the bug."""
        finding = self.get(finding_id)
        first = finding.same_as or finding.id
        for column, value in values.items():
            self._db.execute(
                f"UPDATE findings SET {column} = ? WHERE id = ? OR same_as = ?",  # noqa: S608
                (value, first, first),
            )
        return self.get(finding.id)

    def set_status(self, finding_id: str, status: Verification, note: str = "") -> Finding:
        return self._update(finding_id, status=status.value, status_note=note)

    def set_note(self, finding_id: str, note: str) -> Finding:
        """What a check saw, when it does not settle the status."""
        return self._update(finding_id, status_note=note)

    def set_severity(self, finding_id: str, severity: Severity) -> Finding:
        """A person's own rating."""
        return self._update(finding_id, severity=severity.value)

    def merge(self, finding_id: str, into: str) -> Finding:
        """Two bugs are one: ``finding_id`` becomes another sighting of ``into``. Its
        records and its old code stay, and both codes find the one bug."""
        kept, gone = self.get(into), self.get(finding_id)
        kept_id, gone_id = kept.same_as or kept.id, gone.same_as or gone.id
        if kept_id != gone_id:
            if Verification.VERIFIED in (kept.status, gone.status):  # confirmed stays confirmed
                note = kept.status_note or gone.status_note
                kept = self.set_status(kept_id, Verification.VERIFIED, note)
            self._db.execute(
                "UPDATE findings SET same_as = ?, status = ?, status_note = ?"
                " WHERE id = ? OR same_as = ?",
                (kept_id, kept.status.value, kept.status_note, gone_id, gone_id),
            )
        return self.get(kept_id)

    def get(self, finding_id: str) -> Finding:
        """By code ("BUG-01", "bug 1") or by the ID in the records (fd_...)."""
        number = bug_number(finding_id)
        if number is None:
            rows = self._db.query("SELECT * FROM findings WHERE id = ?", (finding_id,))
        else:
            rows = self._db.query(
                "SELECT * FROM findings WHERE number = ? ORDER BY same_as, created_at", (number,)
            )
        if not rows:
            raise NotFoundError(f"No finding '{finding_id}'.")
        found = self._load(rows[0])
        return self.get(found.same_as) if number is not None and found.same_as else found

    def bugs(self) -> list[Finding]:
        """Each bug once, in the order found, with how often it was seen. Its severity is
        the worst it was given."""
        order = list(Severity)
        out: dict[str, Finding] = {}
        for f in self.list():
            first = f.same_as or f.id
            if first not in out:
                out[first] = self.get(first)
            else:
                worst = min(out[first].severity, f.severity, key=order.index)
                out[first] = out[first].model_copy(
                    update={"seen": out[first].seen + 1, "severity": worst}
                )
        return list(out.values())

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
