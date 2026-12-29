"""Sentinel's own picture of an app's quality, and what to do next (plan-qa-brain B2,
ADR-038).

Built from stored records only (rule 6), with fixed rules and no model. Each suggestion
says why. The order is: broken first, then not re-checked, then flaky, then never
tested, then changed since the last run, then stale. The model may word things, but it
never decides what is shown first here.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from enum import IntEnum

from pydantic import BaseModel, Field

from sentinel.history.cases import CaseRun, CaseStatus, CaseStore, RunStatus
from sentinel.history.store import HistoryStore, TaskRecord, TaskStatus
from sentinel.reporting.findings import FindingStore, Severity, Verification
from sentinel.services.investigate import INVESTIGATE_MARK
from sentinel.services.tasks import role_of
from sentinel.workspace.knowledge import KnowledgeStore, NavStatus
from sentinel.workspace.locators import LocatorStore
from sentinel.workspace.profiles import Project

STALE_DAYS = 3  # a site not checked for this long is worth a fresh look


class Rank(IntEnum):
    """Lower comes first."""

    SETUP = 0  # nothing behind the login can be checked yet
    BROKEN = 1  # failed in the last run, or a serious finding nobody re-checked
    NOT_RECHECKED = 2
    FLAKY = 3
    NEVER_TESTED = 4
    CHANGED = 5
    STALE = 6


class Suggestion(BaseModel):
    rank: Rank
    label: str  # what to do, in plain words
    why: str  # the reason, from the records
    command: str  # the hidden shortcut it runs (ADR-037)

    @property
    def text(self) -> str:
        return f"{self.label} ({self.why})"


class QualityPicture(BaseModel):
    """What Sentinel knows about one project's quality right now."""

    runs: int = 0
    last_run: TaskRecord | None = None
    open_findings: int = 0
    failing: list[str] = Field(default_factory=list[str])  # case ids, latest run failed
    flaky: list[str] = Field(default_factory=list[str])
    never_run: list[str] = Field(default_factory=list[str])
    drafts: int = 0
    roles_unchecked: list[str] = Field(default_factory=list[str])
    modules_without_cases: list[str] = Field(default_factory=list[str])
    menu_left: int = 0
    healed: int = 0  # elements that changed and were found another way
    healed_pages: list[str] = Field(default_factory=list[str])
    suggestions: list[Suggestion] = Field(default_factory=list[Suggestion])

    def since_lines(self, now: datetime | None = None) -> list[str]:
        """At most 3 short lines for the start of a chat: last run, what is open, what
        changed."""
        lines: list[str] = []
        if self.last_run is not None:
            when = _ago(self.last_run.created_at, now)
            how = {
                TaskStatus.DONE: "finished",
                TaskStatus.FAILED: "failed",
                TaskStatus.CANCELLED: "was stopped",
                TaskStatus.INTERRUPTED: "was cut off",
            }.get(self.last_run.status, "did not finish")
            lines.append(
                f"Last run {when} {how}: {_short(self.last_run.summary or '(no summary)')}"
            )
        open_parts = [
            _count(self.open_findings, "finding", "not re-checked"),
            _count(len(self.failing), "case", "failing"),
            _count(len(self.flaky), "case", "flaky"),
            _count(len(self.roles_unchecked), "role", "never checked"),
        ]
        if parts := [p for p in open_parts if p]:
            lines.append("Open: " + ", ".join(parts) + ".")
        if self.healed:
            pages = ", ".join(self.healed_pages[:2])
            lines.append(
                f"Changed: {self.healed} element(s) on {pages} look different from before "
                "(found them another way)."
            )
        return lines[:3]


def picture(
    project: Project,
    roles: Sequence[str] = (),
    *,
    has_login: bool = True,
    now: datetime | None = None,
    aside: Callable[[str], bool] = lambda _title: False,
) -> QualityPicture:
    """The quality picture of one project, from its records. ``aside``: titles the person
    asked to leave alone; they are counted, never suggested."""
    now = now or datetime.now(UTC)
    tasks = HistoryStore(project.db, project.log_dir).list(200)
    findings = [f for f in FindingStore(project.db).bugs() if f.status is Verification.UNVERIFIED]
    cases_store = CaseStore(project.db)
    cases = cases_store.list()
    runs = cases_store.runs()
    knowledge = KnowledgeStore(project.db)
    healed = [r for r in LocatorStore(project.db).all() if r.healed]

    by_case: dict[str, list[CaseRun]] = {}
    for run in runs:  # oldest first
        by_case.setdefault(run.case_id, []).append(run)
    bad = (RunStatus.FAILED, RunStatus.BLOCKED)
    failing = [c for c, rs in by_case.items() if rs[-1].status in bad]
    flaky = [
        c
        for c, rs in by_case.items()
        if c not in failing
        and len({r.status for r in rs[-4:]} & {RunStatus.PASSED, *bad}) == 2
        and any(r.status is RunStatus.PASSED for r in rs[-4:])
    ]
    approved = [c for c in cases if c.status is CaseStatus.APPROVED]
    never_run = [c.id for c in approved if c.id not in by_case]
    checked = {role_of(t.instruction) for t in tasks if INVESTIGATE_MARK in t.instruction}
    areas = {c.area.lower() for c in cases if c.area}
    modules = [w.module for w in knowledge.workflows() if w.module.lower() not in areas]
    menu_left = sum(n.status == NavStatus.PENDING for n in knowledge.navigation())
    looks = [t for t in tasks if INVESTIGATE_MARK in t.instruction]

    pic = QualityPicture(
        runs=len(tasks),
        last_run=tasks[0] if tasks else None,
        open_findings=len(findings),
        failing=failing,
        flaky=flaky,
        never_run=never_run,
        drafts=sum(c.status is CaseStatus.DRAFT for c in cases),
        roles_unchecked=[r for r in roles if r not in checked],
        modules_without_cases=modules,
        menu_left=menu_left,
        healed=len(healed),
        healed_pages=list(dict.fromkeys(r.page for r in healed)),
    )
    out: list[Suggestion] = []
    if not has_login:
        out.append(
            Suggestion(
                rank=Rank.SETUP,
                label="Save a test login",
                why="pages behind the login cannot be checked yet",
                command="/login",
            )
        )
    title = {c.id: c.title for c in cases}
    last = {c: rs[-1] for c, rs in by_case.items()}
    for case_id in [c for c in failing if not aside(title.get(c, ""))][:2]:
        run = last[case_id]
        out.append(
            Suggestion(
                rank=Rank.BROKEN,
                label=f"Run {case_id} again",
                why=f"{_short(title.get(case_id, ''), 40)}. It {run.status.value} "
                f"{_ago(run.created_at, now)}, {_short(run.actual, 60)}",
                command=f"/runcases {case_id}",
            )
        )
    serious = (Severity.CRITICAL, Severity.HIGH)
    wanted = [f for f in findings if not aside(f.title)]
    for f in sorted(wanted, key=lambda f: (f.severity not in serious, f.created_at)):
        out.append(
            Suggestion(
                rank=Rank.BROKEN if f.severity in serious else Rank.NOT_RECHECKED,
                label=f"Check {f.code} again",
                why=f"{_short(f.title, 60)}. {f.severity.value.capitalize()} bug, "
                "not checked again yet",
                command=f"/recheck {f.code}",
            )
        )
    for case_id in [c for c in flaky if not aside(title.get(c, ""))][:1]:
        out.append(
            Suggestion(
                rank=Rank.FLAKY,
                label=f"Run {case_id} again",
                why="it passed and failed in its last runs: flaky or a timing bug",
                command=f"/runcases {case_id}",
            )
        )
    for role in pic.roles_unchecked[:2]:
        out.append(
            Suggestion(
                rank=Rank.NEVER_TESTED,
                label=f"Check the site as {role}",
                why=f"the {role} login is saved but the site was never checked as {role}",
                command=f"/investigate {role}",
            )
        )
    if never_run:
        out.append(
            Suggestion(
                rank=Rank.NEVER_TESTED,
                label="Run the new cases",
                why=f"Approved but never run: {', '.join(never_run[:3])}"
                + (f" and {len(never_run) - 3} more" if len(never_run) > 3 else ""),
                command="/runcases " + " ".join(never_run[:10]),
            )
        )
    if pic.drafts:
        out.append(
            Suggestion(
                rank=Rank.NEVER_TESTED,
                label="Run the draft cases",
                why=f"{pic.drafts} written but not run yet; a run approves them",
                command="/runall",
            )
        )
    for module in modules[:2]:
        out.append(
            Suggestion(
                rank=Rank.NEVER_TESTED,
                label=f"Write test cases for {module}",
                why=f"I learned how {module} works but it has no test cases",
                command=f"/qa {module}",
            )
        )
    if menu_left:
        out.append(
            Suggestion(
                rank=Rank.NEVER_TESTED,
                label="Learn more of the menu",
                why=f"{menu_left} not explored yet",
                command="/explore",
            )
        )
    if not looks:
        out.append(
            Suggestion(
                rank=Rank.NEVER_TESTED,
                label="Check if the site works",
                why="it was never checked from start to end",
                command="/investigate",
            )
        )
    if healed:
        out.append(
            Suggestion(
                rank=Rank.CHANGED,
                label="Check the site again",
                why=f"{len(healed)} element(s) on {', '.join(pic.healed_pages[:2])} changed",
                command="/investigate",
            )
        )
    elif looks and _days(looks[0].created_at, now) >= STALE_DAYS:
        out.append(
            Suggestion(
                rank=Rank.STALE,
                label="Check the site again",
                why=f"last checked {_ago(looks[0].created_at, now)}",
                command="/investigate",
            )
        )
    pic.suggestions = sorted(out, key=lambda s: s.rank)  # stable: order within a rank kept
    return pic


def _days(when: str, now: datetime | None) -> float:
    try:
        then = datetime.fromisoformat(when)
    except ValueError:
        return 0.0
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    return ((now or datetime.now(UTC)) - then).total_seconds() / 86400


def _ago(when: str, now: datetime | None) -> str:
    days = _days(when, now)
    if days < 1 / 24:
        return "just now"
    if days < 1:
        return f"{int(days * 24)} h ago"
    return "yesterday" if days < 2 else f"{int(days)} days ago"


def _short(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3].rsplit(" ", 1)[0].rstrip() + "..."


def _count(n: int, noun: str, what: str) -> str:
    return f"{n} {noun}{'s' if n != 1 else ''} {what}" if n else ""
