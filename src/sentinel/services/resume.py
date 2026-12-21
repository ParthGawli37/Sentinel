"""ResumeService: work a crash, an update or Esc left unfinished (ADR-025).

At start-up the chat offers each project's newest unfinished autonomous job:
1 Continue, 2 Show what was done, 3 Leave it. A job another Sentinel window is still
driving (its process is alive) is not offered. "Leave it" is remembered, so the job is
not offered again; ``/auto resume`` can still continue it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.history.auto import AutoJob, AutoJobStore, JobStatus, StageStatus
from sentinel.runtime.processes import is_alive
from sentinel.services.auto import summary
from sentinel.workspace.profiles import ProjectStore

log = logging.getLogger(__name__)


class Unfinished(BaseModel):
    project: str
    job_id: str
    status: str
    features: list[str]
    done: int  # features whose stages all finished
    title: str  # one plain line for the start screen
    details: str  # what was done, stage by stage


def _done_features(job: AutoJob) -> int:
    finished = (StageStatus.DONE, StageStatus.SKIPPED)
    return sum(
        all(s.status in finished for s in job.stages if s.feature == f) for f in job.features
    )


class ResumeService:
    def __init__(self, home: Path, alive: Callable[[int], bool] = is_alive) -> None:
        self._projects = ProjectStore(home)
        self._alive = alive

    def unfinished(self) -> list[Unfinished]:
        found: list[Unfinished] = []
        for profile in self._projects.list():
            project = self._projects.open(profile.name)
            try:
                job = AutoJobStore(project.db).latest(unfinished=True)
            finally:
                project.close()
            if job is None or job.left:
                continue
            if job.status is JobStatus.RUNNING and job.pid and self._alive(job.pid):
                continue  # another Sentinel window is driving it right now
            done = _done_features(job)
            state = "stopped halfway" if job.status is JobStatus.RUNNING else job.status.value
            found.append(
                Unfinished(
                    project=profile.name,
                    job_id=job.id,
                    status=job.status.value,
                    features=job.features,
                    done=done,
                    title=(
                        f'{profile.name}: autonomous run "{", ".join(job.features)}" '
                        f"({done} of {len(job.features)} features done, {state})"
                    ),
                    details=summary(job),
                )
            )
        if found:
            log.info("Unfinished work found: %s", "; ".join(u.title for u in found))
        return found

    def leave(self, project_name: str, job_id: str) -> None:
        project = self._projects.open(project_name)
        try:
            store = AutoJobStore(project.db)
            try:
                job = store.get(job_id)
            except NotFoundError:
                return
            job.left = True
            store.save(job)
        finally:
            project.close()
        log.info("Left unfinished auto job %s on %s", job_id, project_name)
