"""GuideService: the site guide, from what Sentinel learned (ADR-033).

What / why / how / whom per module from the saved workflows; who can open what from the
latest investigation as each role; one screenshot per module from the run that learned
it. Built from stored records only (rule 6).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from sentinel.evidence.store import EvidenceItem, EvidenceStore
from sentinel.history.store import HistoryStore, StepRecord
from sentinel.reporting.guide import AccessRow, GuideEntry, LocatorRow, SiteGuide, render_guide
from sentinel.services.investigate import (
    INVESTIGATE_MARK,
    RoleRun,
    Verdict,
    access_table,
    pages_seen,
)
from sentinel.services.tasks import role_of
from sentinel.workspace.knowledge import KnowledgeStore, Workflow
from sentinel.workspace.locators import LocatorRecord, LocatorStore, Strength
from sentinel.workspace.profiles import Project, ProjectStore


class GuideService:
    def __init__(self, home: Path) -> None:
        self._projects = ProjectStore(home)

    def guide(self, project_name: str) -> SiteGuide:
        """The guide's content, without writing files (the chat answers from it)."""
        return self._with(project_name, lambda p: self._build(p)[0])

    def build(self, project_name: str) -> Path:
        """Write reports/guide/site-guide.html with its screenshots."""

        def write(p: Project) -> Path:
            guide, shots = self._build(p)
            return render_guide(guide, p.root / "reports" / "guide", shots)

        return self._with(project_name, write)

    def locators(self, project_name: str, page: str = "") -> list[LocatorRecord]:
        """The locator map (ADR-030): every element seen, how to find it, how strong."""
        return self._with(project_name, lambda p: LocatorStore(p.db).all(page))

    def _build(self, p: Project) -> tuple[SiteGuide, dict[str, bytes]]:
        history = HistoryStore(p.db, p.log_dir)
        evidence = EvidenceStore(p.evidence_dir, p.db)
        flows = KnowledgeStore(p.db).workflows()
        roles, access = _access(history, p.profile.roles)
        records = LocatorStore(p.db).all()
        rows = [_row(r) for r in records]
        entries: list[GuideEntry] = []
        shots: dict[str, bytes] = {}
        for i, flow in enumerate(flows, 1):
            name = ""
            shot = _screenshot(history, evidence, flow)
            if shot is not None:
                name = f"module-{i}.png"
                try:
                    shots[name] = evidence.read(shot)
                except (OSError, ValueError):
                    name = ""
            whom = list(flow.roles)
            page = (urlsplit(flow.url).path or "/") if flow.url else ""
            for row in access:  # roles that opened its page, from the records
                if page and row.path == page:
                    whom += [r for r, c in row.cells.items() if c == "opens" and r]
            entries.append(
                GuideEntry(
                    module=flow.module,
                    url=flow.url,
                    purpose=flow.purpose,
                    steps=flow.steps,
                    fields=flow.fields,
                    actions=flow.actions,
                    tabs=flow.tabs,
                    rules=flow.rules,
                    handoffs=flow.handoffs,
                    usage=flow.usage,
                    roles=list(dict.fromkeys(whom)),
                    screenshot=name,
                    locators=[x for x in rows if page and x.page == page and x.uses],
                )
            )
        guide = SiteGuide(
            project=p.profile.name,
            generated_at=datetime.now(UTC).isoformat(),
            entries=entries,
            roles=roles,
            access=access,
            locators=rows,
            weak=[_row(r) for r in records if r.uses and r.strength is Strength.WEAK],
        )
        return guide, shots

    def _with[T](self, project_name: str, fn: Callable[[Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(project)
        finally:
            project.close()


def _row(r: LocatorRecord) -> LocatorRow:
    return LocatorRow(
        page=r.page,
        element=r.name,
        best=r.best,
        strength=r.strength.value,
        uses=r.uses,
        healed=r.healed,
        all="\n".join(f"{k} = {v}" for k, v in r.locators.items()),
    )


def _access(history: HistoryStore, roles: list[str]) -> tuple[list[str], list[AccessRow]]:
    """The latest investigation as each saved role, as an access table."""
    if not roles:
        return [], []
    latest: dict[str, str] = {}
    for task in history.list(500):  # newest first
        role = role_of(task.instruction)
        if role in roles and role not in latest and INVESTIGATE_MARK in task.instruction:
            latest[role] = task.id
    runs = [
        RoleRun(
            role=r,
            task_id=latest[r],
            verdict=Verdict.NOT_CHECKED,
            reason="",
            pages=pages_seen(history.steps(latest[r])),
        )
        for r in roles
        if r in latest
    ]
    return [r.role for r in runs], access_table(runs)


def _screenshot(
    history: HistoryStore, evidence: EvidenceStore, flow: Workflow
) -> EvidenceItem | None:
    """The last screenshot taken before the module's workflow was saved."""
    if not flow.task_id:
        return None
    steps: list[StepRecord] = history.steps(flow.task_id)
    images = {e.id: e for e in evidence.for_task(flow.task_id) if e.media_type.startswith("image")}
    saved = next(
        (
            s.seq
            for s in steps
            if s.tool == "save_workflow" and flow.module.lower() in s.arguments.lower()
        ),
        None,
    )
    before = [s for s in steps if saved is None or s.seq < saved]
    for s in reversed(before):
        shot = next((images[i] for i in s.evidence_ids if i in images), None)
        if shot is not None:
            return shot
    return None
