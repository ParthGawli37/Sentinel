"""Tools shared by every surface: record a finding, remember a fact."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from sentinel.policy.engine import Permission
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.workspace.knowledge import KnowledgeStore, Workflow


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

    @field_validator("evidence_ids", mode="before")
    @classmethod
    def _ids(cls, value: object) -> object:
        """Models sometimes send the list as one string ('["ev_1", ev_2]'): take the IDs."""
        if isinstance(value, str):
            return re.findall(r"ev_[0-9a-f]+", value)
        return value


class NoteArgs(BaseModel):
    text: str = Field(description="A fact about this app worth remembering for next time.")


class WorkflowArgs(BaseModel):
    module: str = Field(description="Module or page name as the navigation shows it.")
    url: str = Field(default="", description="URL of the module's main page.")
    purpose: str = Field(default="", description="What users do here in their daily work.")
    steps: list[str] = Field(
        default_factory=list[str],
        description="The everyday workflow, step by step (open X, fill Y, click Z, see W).",
    )
    tabs: list[str] = Field(default_factory=list[str], description="Tabs and sub-pages.")
    fields: list[str] = Field(
        default_factory=list[str], description="Form fields, filters and table columns."
    )
    actions: list[str] = Field(default_factory=list[str], description="Buttons and actions.")

    @field_validator("steps", "tabs", "fields", "actions", mode="before")
    @classmethod
    def _lists(cls, value: object) -> object:
        """A list sent as one string: split it into lines (or commas when one line)."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    return json.loads(text)
                except ValueError:
                    pass
            parts = text.splitlines() if "\n" in text else text.split(",")
            return [re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", p).strip() for p in parts if p.strip()]
        return value


def common_tools(
    screen: ScreenTracker,
    knowledge: KnowledgeStore,
    findings: FindingStore,
    *,
    workflows_file: Path | None = None,
    project: str = "",
) -> list[ToolSpec]:
    """``workflows_file`` is rewritten after every ``save_workflow`` so a stopped run
    still leaves the list so far on disk."""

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

    def save_workflow(a: WorkflowArgs, ctx: ToolContext) -> ToolOutput:
        flow = knowledge.save_workflow(Workflow(**a.model_dump(), task_id=ctx.task_id))
        if workflows_file is not None:
            workflows_file.parent.mkdir(parents=True, exist_ok=True)
            workflows_file.write_text(knowledge.workflows_markdown(project), encoding="utf-8")
        done = [f.module for f in knowledge.workflows()]
        return ToolOutput(
            observation=f"Workflow of {flow.module} saved. Documented so far: "
            f"{', '.join(done)}. Go on with the next module."
        )

    return [
        ToolSpec(
            "save_workflow",
            "Write down one module's workflow as soon as you have explored it: its page, "
            "what users do there, the steps, tabs, fields and buttons. Saved at once, so "
            "nothing is lost if the run stops.",
            WorkflowArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:knowledge",
            save_workflow,
        ),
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
