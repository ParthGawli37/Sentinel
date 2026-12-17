"""The project summary: every run of a project and how its issues changed over time.

Built only from stored task, step, finding and evidence records (CLAUDE.md rule 6).
The same issue found on two runs is matched by its page and a similar title, since
the model words titles a little differently each time.
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from pydantic import BaseModel

from sentinel.history.store import TaskRecord
from sentinel.reporting.findings import Finding, Severity, Verification
from sentinel.reporting.model import OUTCOME_COLORS, SEVERITY_COLORS

RUN_COLORS = {
    "passed": OUTCOME_COLORS["ok"],
    "issues": OUTCOME_COLORS["problem"],
    "incomplete": OUTCOME_COLORS["denied"],
}
_SEV_ORDER = {s.value: i for i, s in enumerate(Severity)}  # critical first
_WORD = re.compile(r"[a-z0-9]+")
SIMILAR = 0.6
STATES = ("new", "open", "not seen")


class RunInput(BaseModel):
    """What the service hands over for one run."""

    task: TaskRecord
    steps: int
    findings: list[Finding]
    pages: dict[str, str]  # finding id -> page URL


class Segment(BaseModel):
    severity: str
    value: int
    color: str


class RunRow(BaseModel):
    task_id: str
    started: str
    instruction: str
    outcome: str  # passed, issues, incomplete
    color: str
    steps: int
    findings: int
    by_severity: dict[str, int]
    segments: list[Segment]  # for the stacked bar, critical at the bottom
    height: float  # findings / max findings over runs (0..1)


class Issue(BaseModel):
    title: str
    severity: str
    page: str
    state: str  # new, open, not seen
    runs: int
    first_seen: str
    last_seen: str
    task_ids: list[str]
    verified: bool


class ProjectSummary(BaseModel):
    project: str
    generated_at: str
    runs: list[RunRow]  # oldest first
    issues: list[Issue]
    outcome_counts: dict[str, int]
    pass_rate: float
    state_counts: dict[str, int]

    @property
    def latest(self) -> RunRow | None:
        return self.runs[-1] if self.runs else None


def run_outcome(task: TaskRecord, findings: int) -> str:
    if task.status.value != "done":
        return "incomplete"
    return "issues" if findings else "passed"


def _norm(title: str) -> str:
    return " ".join(_WORD.findall(title.lower()))


def _path(url: str) -> str:
    return re.sub(r"^https?://[^/]+", "", url).split("?", 1)[0].rstrip("/") or "/"


def _same(a: Issue, title: str, page: str) -> bool:
    same_page = _path(a.page) == _path(page) if a.page and page else True
    ratio = SequenceMatcher(None, _norm(a.title), _norm(title)).ratio()
    return (ratio >= SIMILAR and same_page) or ratio >= 0.85


def build_summary(*, project: str, generated_at: str, runs: list[RunInput]) -> ProjectSummary:
    ordered = sorted(runs, key=lambda r: r.task.created_at)
    live = {
        r.task.id: [f for f in r.findings if f.status is not Verification.REJECTED] for r in ordered
    }
    top = max((len(v) for v in live.values()), default=0)

    rows: list[RunRow] = []
    for r in ordered:
        found = live[r.task.id]
        sev = Counter(f.severity.value for f in found)
        rows.append(
            RunRow(
                task_id=r.task.id,
                started=r.task.created_at,
                instruction=r.task.instruction,
                outcome=(o := run_outcome(r.task, len(found))),
                color=RUN_COLORS[o],
                steps=r.steps,
                findings=len(found),
                by_severity={s.value: sev.get(s.value, 0) for s in Severity},
                segments=[
                    Segment(severity=s.value, value=sev[s.value], color=SEVERITY_COLORS[s.value])
                    for s in Severity
                    if sev.get(s.value)
                ],
                height=len(found) / top if top else 0.0,
            )
        )

    issues: list[Issue] = []
    for r in ordered:
        for f in live[r.task.id]:
            page = r.pages.get(f.id, f.url)
            match = next((i for i in issues if _same(i, f.title, page)), None)
            if match is None:
                issues.append(
                    Issue(
                        title=f.title,
                        severity=f.severity.value,
                        page=page,
                        state="",
                        runs=1,
                        first_seen=r.task.created_at,
                        last_seen=r.task.created_at,
                        task_ids=[r.task.id],
                        verified=f.status is Verification.VERIFIED,
                    )
                )
                continue
            if r.task.id not in match.task_ids:
                match.runs += 1
                match.task_ids.append(r.task.id)
            match.last_seen = r.task.created_at
            match.verified = match.verified or f.status is Verification.VERIFIED
            if _SEV_ORDER[f.severity.value] < _SEV_ORDER[match.severity]:
                match.severity = f.severity.value

    latest = ordered[-1].task.id if ordered else ""
    for i in issues:
        if latest not in i.task_ids:
            i.state = "not seen"
        else:
            i.state = "new" if i.task_ids == [latest] else "open"
    issues.sort(key=lambda i: (STATES.index(i.state), _SEV_ORDER[i.severity]))

    outcomes = Counter(r.outcome for r in rows)
    finished = outcomes["passed"] + outcomes["issues"]
    return ProjectSummary(
        project=project,
        generated_at=generated_at,
        runs=rows,
        issues=issues,
        outcome_counts={k: outcomes.get(k, 0) for k in RUN_COLORS},
        pass_rate=outcomes["passed"] / finished if finished else 0.0,
        state_counts={
            k: sum(1 for i in issues if i.state == k) for k in ("new", "open", "not seen")
        },
    )
