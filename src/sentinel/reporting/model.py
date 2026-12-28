"""The report data model, built only from stored records (CLAUDE.md rule 6)."""

from __future__ import annotations

import re
from collections import Counter

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceItem
from sentinel.history.store import StepRecord, TaskRecord
from sentinel.reporting.findings import Finding, Severity, Verification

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

    @property
    def evidence_by_id(self) -> dict[str, EvidenceItem]:
        return {e.id: e for e in self.evidence}

    @property
    def verdict(self) -> str:
        if self.task.status.value != "done":
            return f"Incomplete ({self.task.status.value})"
        return "Issues found" if self.findings else "No issues found"

    @property
    def verdict_tone(self) -> str:
        if self.task.status.value != "done":
            return "warn"
        return "bad" if self.findings else "ok"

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
    )
