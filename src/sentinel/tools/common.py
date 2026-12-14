"""Tools shared by every surface: record a finding, remember a fact."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field

from sentinel.policy.engine import Permission
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.workspace.knowledge import KnowledgeStore


@dataclass
class ScreenTracker:
    """Remembers how to capture the surface (browser or device) used most recently."""

    capture: Callable[[], tuple[str, bytes]] | None = None


class FindingArgs(BaseModel):
    title: str = Field(description="Short title of the problem.")
    severity: Severity
    description: str = Field(description="What is wrong and how to reproduce it.")
    expected: str
    actual: str
    evidence_ids: list[str] = Field(
        default_factory=list[str],
        description="Evidence IDs (from earlier observations) that show the problem.",
    )


class NoteArgs(BaseModel):
    text: str = Field(description="A fact about this app worth remembering for next time.")


def common_tools(
    screen: ScreenTracker, knowledge: KnowledgeStore, findings: FindingStore
) -> list[ToolSpec]:
    def record(a: FindingArgs, ctx: ToolContext) -> ToolOutput:
        where, artifacts = "", []
        if screen.capture is not None:
            where, shot = screen.capture()
            artifacts = [Artifact("screenshot", "image/png", shot, f"finding: {a.title}")]

        def link(ids: list[str]) -> None:
            cited = [i for i in a.evidence_ids if i.startswith("ev_")]
            findings.add(
                task_id=ctx.task_id,
                title=a.title,
                severity=a.severity,
                description=a.description,
                expected=a.expected,
                actual=a.actual,
                url=where,
                evidence_ids=[*ids[1:], *cited] or ids,
            )

        return ToolOutput(
            observation=f"Finding recorded (unverified): {a.title}",
            artifacts=artifacts,
            on_stored=link,
        )

    def remember(a: NoteArgs, _ctx: ToolContext) -> ToolOutput:
        knowledge.add_note(a.text, source="agent")
        return ToolOutput(observation="Noted for future runs.")

    return [
        ToolSpec(
            "record_finding",
            "Record a bug or problem you observed, citing evidence IDs. A screenshot of the "
            "current screen is attached automatically. Findings start as unverified.",
            FindingArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:findings",
            record,
        ),
        ToolSpec(
            "remember",
            "Save a short fact about this app (navigation, test data, quirks) for future runs.",
            NoteArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:knowledge",
            remember,
        ),
    ]
