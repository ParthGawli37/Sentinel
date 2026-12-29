"""Autonomous QA jobs (ADR-018): a queue of stages per feature, saved after every stage
so a stopped or crashed job resumes where it was."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from sentinel.core.errors import NotFoundError
from sentinel.core.ids import new_id
from sentinel.storage.db import Database

STAGES = ("learn", "design", "run", "save")


class StageStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    SKIPPED = "skipped"  # nothing to do (e.g. the feature is already documented)
    BLOCKED = "blocked"  # failed after every try; the job moved on


class JobStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"  # every feature went through design, run and save
    PARTIAL = "partial"  # some features finished, others are blocked; resume retries them
    STOPPED = "stopped"  # stopped by a person; resumable
    FAILED = "failed"  # nothing could go on (e.g. no model key); resumable once fixed


class AutoStage(BaseModel):
    feature: str
    stage: str
    status: StageStatus = StageStatus.PENDING
    tries: int = 0
    note: str = ""
    cases: list[str] = Field(default_factory=list[str])
    files: list[str] = Field(default_factory=list[str])
    passed: int = 0
    failed: int = 0
    blocked: int = 0


class AutoRound(BaseModel):
    """One repeat of the approved cases (``--every``): only what changed."""

    at: str
    batch: str
    passed: int
    failed: int
    new_failures: list[str] = Field(default_factory=list[str])
    fixed: list[str] = Field(default_factory=list[str])
    report: str = ""


class AutoJob(BaseModel):
    id: str
    features: list[str]
    every_minutes: int = 0
    said: str = ""  # the job in the person's own words
    status: JobStatus = JobStatus.RUNNING
    reason: str = ""
    stages: list[AutoStage]
    rounds: list[AutoRound] = Field(default_factory=list[AutoRound])
    last: dict[str, str] = Field(default_factory=dict[str, str])  # case ID -> last status
    pid: int = 0  # the Sentinel process driving it, to tell a crash from another window
    left: bool = False  # the person chose "leave it" at start-up: do not offer it again
    created_at: str
    updated_at: str

    def stage(self, feature: str, name: str) -> AutoStage:
        return next(s for s in self.stages if s.feature == feature and s.stage == name)

    @property
    def cases(self) -> list[str]:
        return [c for s in self.stages if s.stage == "design" for c in s.cases]


def _now() -> str:
    return datetime.now(UTC).isoformat()


class AutoJobStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, features: list[str], every_minutes: int = 0, said: str = "") -> AutoJob:
        now = _now()
        job = AutoJob(
            id=new_id("auto"),
            features=features,
            every_minutes=every_minutes,
            said=said,
            stages=[AutoStage(feature=f, stage=s) for f in features for s in STAGES],
            created_at=now,
            updated_at=now,
        )
        self._db.execute(
            "INSERT INTO auto_jobs (id, status, data, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (job.id, job.status.value, job.model_dump_json(), now, now),
        )
        return job

    def save(self, job: AutoJob) -> AutoJob:
        job.updated_at = _now()
        self._db.execute(
            "UPDATE auto_jobs SET status = ?, data = ?, updated_at = ? WHERE id = ?",
            (job.status.value, job.model_dump_json(), job.updated_at, job.id),
        )
        return job

    def get(self, job_id: str) -> AutoJob:
        rows = self._db.query("SELECT data FROM auto_jobs WHERE id = ?", (job_id,))
        if not rows:
            raise NotFoundError(f"No autonomous job {job_id}.")
        return AutoJob.model_validate_json(rows[0]["data"])

    def latest(self, unfinished: bool = False) -> AutoJob | None:
        sql = "SELECT data FROM auto_jobs"
        if unfinished:
            sql += " WHERE status != 'done'"
        rows = self._db.query(sql + " ORDER BY created_at DESC, rowid DESC LIMIT 1")
        return AutoJob.model_validate_json(rows[0]["data"]) if rows else None
