"""The report data model, built only from stored records (CLAUDE.md rule 6)."""

from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceItem
from sentinel.history.store import StepRecord, TaskRecord
from sentinel.reporting.findings import Finding, Severity, Verification
from sentinel.reporting.places import Place, Places, grouped

_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "application/json": ".json",
    "text/html": ".html",
    "text/plain": ".txt",
}


_URL = re.compile(r"https?://\S+")


def evidence_filename(item: EvidenceItem) -> str:
    return item.id + _EXT.get(item.media_type, ".bin")


# Colours: status palette for severity and outcomes, one blue for magnitude bars.
SEVERITY_COLORS = {
    "critical": "#b42318",
    "high": "#dc3c3d",
    "medium": "#f18a59",
    "low": "#8a94a6",
}
OUTCOME_COLORS = {"ok": "#0aac23", "problem": "#dc3c3d", "denied": "#fbb315"}
BAR_BLUE = "#2370cd"


class Bar(BaseModel):
    """One bar of a chart. ``share`` is value / largest value (0..1), for widths."""

    label: str
    value: int
    color: str
    share: float


def _bars(items: list[tuple[str, int, str]], *, of_total: bool = False) -> list[Bar]:
    base = sum(v for _, v, _ in items) if of_total else max((v for _, v, _ in items), default=0)
    return [Bar(label=k, value=v, color=c, share=(v / base if base else 0.0)) for k, v, c in items]


def finding_shots(finding: Finding, by_id: dict[str, EvidenceItem]) -> list[EvidenceItem]:
    """Screenshots for a finding: the ones the agent cited first (they show the page
    where the problem was seen), then the one taken when it was recorded."""
    shots = [by_id[i] for i in finding.evidence_ids if i in by_id and by_id[i].kind == "screenshot"]
    return sorted(shots, key=lambda e: e.note.startswith("finding:"))


def case_shot(
    cited: list[str], findings: list[Finding], evidence: list[EvidenceItem]
) -> EvidenceItem | None:
    """The picture that shows a test case's result: the one cited for the result, else the
    one of the bug it found, else the last thing on screen."""
    shots = [e for e in evidence if e.kind == "screenshot"]
    by_id = {e.id: e for e in shots}
    for eid in cited:
        if eid in by_id:
            return by_id[eid]
    for f in findings:
        if found := finding_shots(f, by_id):
            return found[0]
    return shots[-1] if shots else None


def finding_page(finding: Finding, by_id: dict[str, EvidenceItem]) -> str:
    """The page a finding is about: the URL in its first cited screenshot's note,
    else where the browser was when it was recorded."""
    for e in finding_shots(finding, by_id):
        m = _URL.search(e.note)
        if m:
            return m.group(0)
    return finding.url


def step_outcome(step: StepRecord) -> str:
    if step.decision == "deny":
        return "denied"
    return "ok" if step.ok else "problem"


class Shot(BaseModel):
    """A screenshot placed in the gallery, tied to the step that took it."""

    evidence: EvidenceItem
    step: int | None
    tool: str
    caption: str


class StepWords(BaseModel):
    """A step in plain words: what was done, why, and how it went."""

    what: str
    why: str = ""
    result: str = "done"


class DoneStep(BaseModel):
    """One step under the page it was on."""

    step: StepRecord
    words: StepWords
    shot: EvidenceItem | None = None


class PageSteps(BaseModel):
    """What was done on one page of the app, and the bugs seen there."""

    place: Place
    steps: list[DoneStep] = []
    findings: list[Finding] = []

    @property
    def problems(self) -> int:
        return sum(step_outcome(s.step) == "problem" for s in self.steps)

    @property
    def said(self) -> str:
        """``8 steps, 1 with a problem, 2 bugs``."""
        parts = [_n(len(self.steps), "step")] if self.steps else []
        if self.problems:
            parts.append(f"{self.problems} with a problem")
        if self.findings:
            parts.append(_n(len(self.findings), "bug"))
        return ", ".join(parts)


class ModulePages(BaseModel):
    name: str
    pages: list[PageSteps]


def _n(count: int, what: str) -> str:
    return f"{count} {what}{'' if count == 1 else 's'}"


_PART = re.compile(r"^Do this part now, and only this part: (.+?)(?=\n\n|\Z)", re.M | re.S)
_ADDED = re.compile(r"\n\s*\nThe person's own words were: .*", re.S)  # what the chat adds
TITLE_ROOM = 110


def job_title(instruction: str) -> str:
    """A short title for a job: its own words without what the chat added, cut after a
    sentence. The whole request is further down in the report."""
    part = _PART.search(instruction)
    text = part.group(1) if part else _ADDED.sub("", instruction)
    text = next((" ".join(x.split()) for x in text.splitlines() if x.strip()), "Job")
    if len(text) <= TITLE_ROOM:
        return text
    end = text.rfind(". ", 20, TITLE_ROOM)
    if end > 0:
        return re.sub(r"\s+\d+\.$", "", text[: end + 1])  # not the number of the next point
    return text[:TITLE_ROOM].rsplit(" ", 1)[0].rstrip(",;:") + " ..."


def page_steps(
    steps: list[StepRecord],
    findings: list[Finding],
    evidence: list[EvidenceItem],
    places: Places,
    words: dict[int, StepWords] | None = None,
) -> list[ModulePages]:
    """The steps of a job by module and page, in the order the pages were reached. A step
    is on the page its evidence shows; one that shows none is on the page before it."""
    by_id = {e.id: e for e in evidence}
    words = words or {}

    def place_of(note: str) -> Place | None:
        if found := _URL.search(note):
            return places.of_url(found.group(0)) or Place("Start page")
        return Place("App screens") if "android://" in note else None

    at: list[Place | None] = []
    now: Place | None = None
    for s in steps:
        items = [by_id[i] for i in s.evidence_ids if i in by_id]
        items.sort(key=lambda e: e.kind != "screenshot")
        now = next((p for e in items if (p := place_of(e.note)) is not None), now)
        at.append(now)
    first = next((p for p in at if p is not None), Place("General"))
    pages: dict[Place, PageSteps] = {}
    step_place: dict[str, Place] = {}
    for s, found in zip(steps, at, strict=True):
        place = found or first
        shot = next(
            (by_id[i] for i in s.evidence_ids if i in by_id and by_id[i].kind == "screenshot"),
            None,
        )
        said = words.get(s.seq) or StepWords(what=s.tool.replace("_", " ").capitalize())
        pages.setdefault(place, PageSteps(place=place)).steps.append(
            DoneStep(step=s, words=said, shot=shot)
        )
        step_place.update(dict.fromkeys(s.evidence_ids, place))
    for f in findings:
        seen = next((step_place[i] for i in f.evidence_ids if i in step_place), None)
        place = place_of(finding_page(f, by_id)) or seen or first
        pages.setdefault(place, PageSteps(place=place)).findings.append(f)
    return [
        ModulePages(name=name, pages=[p for g in groups for p in g.items])
        for name, groups in grouped(pages.values(), lambda p: p.place)
    ]


class ReportCounts(BaseModel):
    steps: int
    steps_failed: int
    steps_denied: int
    findings: int
    by_severity: dict[str, int]
    by_status: dict[str, int]
    evidence: int
    screenshots: int


class TaskReport(BaseModel):
    project: str
    generated_at: str
    task: TaskRecord
    steps: list[StepRecord]
    findings: list[Finding]
    evidence: list[EvidenceItem]
    counts: ReportCounts
    modules: list[ModulePages] = []

    @property
    def title(self) -> str:
        return job_title(self.task.instruction)

    @property
    def pages(self) -> list[PageSteps]:
        return [p for m in self.modules for p in m.pages]

    @property
    def stopped(self) -> bool:
        """Ended before the job was done: what it did says nothing about the rest."""
        return self.task.status.value != "done"

    @property
    def evidence_by_id(self) -> dict[str, EvidenceItem]:
        return {e.id: e for e in self.evidence}

    @property
    def verdict(self) -> str:
        if self.task.status.value != "done":
            return f"Incomplete ({self.task.status.value})"
        if self.findings:
            return "Issues found"
        # A green "no issues" above steps marked as a problem would mislead.
        n = self.steps_with_problem
        return f"{n} step{'' if n == 1 else 's'} with a problem" if n else "No issues found"

    @property
    def verdict_tone(self) -> str:
        if self.task.status.value != "done":
            return "warn"
        if self.findings:
            return "bad"
        return "warn" if self.steps_with_problem else "ok"

    @property
    def steps_with_problem(self) -> int:
        return sum(p.problems for p in self.pages)

    @property
    def severity_bars(self) -> list[Bar]:
        return _bars([(k, v, SEVERITY_COLORS[k]) for k, v in self.counts.by_severity.items()])

    @property
    def outcome_bars(self) -> list[Bar]:
        c = Counter(step_outcome(s) for s in self.steps)
        items = [(k, c.get(k, 0), col) for k, col in OUTCOME_COLORS.items()]
        return _bars(items, of_total=True)

    @property
    def tool_bars(self) -> list[Bar]:
        c = Counter(s.tool for s in self.steps)
        return _bars([(k, v, BAR_BLUE) for k, v in c.most_common()])

    @property
    def shots(self) -> list[Shot]:
        """Every screenshot, in the order taken, captioned from its record."""
        step_of = {eid: s for s in self.steps for eid in s.evidence_ids}
        out: list[Shot] = []
        for e in self.evidence:
            if e.kind != "screenshot":
                continue
            st = step_of.get(e.id)
            out.append(
                Shot(
                    evidence=e,
                    step=st.seq if st else None,
                    tool=st.tool if st else e.tool,
                    caption=e.note,
                )
            )
        return out

    @property
    def step_shot(self) -> dict[int, EvidenceItem]:
        return {s.step: s.evidence for s in self.shots if s.step is not None}

    def finding_page(self, finding: Finding) -> str:
        return finding_page(finding, self.evidence_by_id)

    def finding_shots(self, finding: Finding) -> list[EvidenceItem]:
        return finding_shots(finding, self.evidence_by_id)


def build_task_report(
    *,
    project: str,
    generated_at: str,
    task: TaskRecord,
    steps: list[StepRecord],
    findings: list[Finding],
    evidence: list[EvidenceItem],
    places: Places | None = None,
    words: dict[int, StepWords] | None = None,
) -> TaskReport:
    sev = Counter(f.severity.value for f in findings)
    status = Counter(f.status.value for f in findings)
    counts = ReportCounts(
        steps=len(steps),
        steps_failed=sum(1 for s in steps if not s.ok and s.decision != "deny"),
        steps_denied=sum(1 for s in steps if s.decision == "deny"),
        findings=len(findings),
        by_severity={s.value: sev.get(s.value, 0) for s in Severity},
        by_status={v.value: status.get(v.value, 0) for v in Verification},
        evidence=len(evidence),
        screenshots=sum(1 for e in evidence if e.kind == "screenshot"),
    )
    order = {s: i for i, s in enumerate(Severity)}
    return TaskReport(
        project=project,
        generated_at=generated_at,
        task=task,
        steps=steps,
        findings=sorted(findings, key=lambda f: order[f.severity]),
        evidence=evidence,
        counts=counts,
        modules=page_steps(steps, findings, evidence, places or Places([]), words),
    )
