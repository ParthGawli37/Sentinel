"""Tools shared by every surface: record a finding, remember a fact."""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from sentinel.core.errors import NotFoundError
from sentinel.policy.engine import Permission
from sentinel.reporting.bugs import SEVERITY_RULE, Severity
from sentinel.reporting.findings import FindingStore
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.workspace.knowledge import KnowledgeStore, NavItem, NavStatus, Workflow


@dataclass
class ScreenTracker:
    """Remembers how to capture the surface (browser or device) used most recently."""

    capture: Callable[[], tuple[str, bytes]] | None = None

    def take(self) -> tuple[str, bytes] | None:
        return self.capture() if self.capture is not None else None


class FindingArgs(BaseModel):
    title: str = Field(description="Short title: what is wrong and where, in the words on screen.")
    severity: Severity = Field(description=SEVERITY_RULE)
    description: str = Field(description="What is wrong and how to reproduce it.")
    expected: str
    actual: str
    evidence_ids: list[str] = Field(
        default_factory=list[str],
        description="Evidence IDs (from earlier observations) that show the problem.",
    )
    same_as: str = Field(
        default="",
        description="Code of a bug already in the list (BUG-03) when this is that same bug.",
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
    purpose: str = Field(
        default="", description="Which users come here and what they want to get done."
    )
    steps: list[str] = Field(
        default_factory=list[str],
        description="The everyday workflow, step by step (open X, fill Y, click Z, see W).",
    )
    tabs: list[str] = Field(default_factory=list[str], description="Tabs and sub-pages.")
    fields: list[str] = Field(
        default_factory=list[str], description="Form fields, filters and table columns."
    )
    actions: list[str] = Field(default_factory=list[str], description="Buttons and actions.")
    roles: list[str] = Field(
        default_factory=list[str],
        description="Who uses it: the role you are signed in as, and any roles the page "
        "names (e.g. 'only Admin can approve').",
    )
    rules: list[str] = Field(
        default_factory=list[str],
        description="Rules you saw: required fields, limits, formats and the messages shown.",
    )

    handoffs: list[str] = Field(
        default_factory=list[str],
        description="Whose work this becomes next and where they see it, only if the page "
        "shows it (e.g. 'a submitted payment waits for the manager in Reconciliation').",
    )

    usage: list[str] = Field(
        default_factory=list[str],
        description="One line for each kind of user, starting with the role: when they come "
        "here, what for, and how (e.g. 'Tenant: when the monthly bill arrives, to pay it; "
        "opens the bill and presses Pay').",
    )

    @field_validator(
        "steps",
        "tabs",
        "fields",
        "actions",
        "roles",
        "rules",
        "handoffs",
        "usage",
        mode="before",
    )
    @classmethod
    def _lists(cls, value: object, info: ValidationInfo) -> object:
        """A list sent as one string: split it into lines (or commas when one line)."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    return json.loads(text)
                except ValueError:
                    pass
            parts = (
                text.splitlines() if "\n" in text or info.field_name == "usage" else text.split(",")
            )
            return [re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", p).strip() for p in parts if p.strip()]
        return value


class NavEntry(BaseModel):
    label: str = Field(description="The menu item's text as the app shows it.")
    parent: str = Field(default="", description="Label of the menu it sits under, if any.")
    url: str = Field(default="", description="Where its link goes, if you can see it.")


class NavigationArgs(BaseModel):
    items: list[NavEntry] = Field(
        description="Every navigation item in the order the app shows it: top bar left to "
        "right, then the sidebar or menu top to bottom. Sub-menu items carry their parent."
    )

    @field_validator("items", mode="before")
    @classmethod
    def _items(cls, value: object) -> object:
        """Also accept lines like "Admin > Users | /admin/users" (one string or a list)."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    value = json.loads(text)
                except ValueError:
                    value = text.splitlines()
            else:
                value = text.splitlines()
        if isinstance(value, list):
            return [_entry(v) if isinstance(v, str) else v for v in value]  # type: ignore[misc]
        return value


def _entry(line: str) -> dict[str, str]:
    line = re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", line).strip()
    where, _, url = line.partition("|")
    parent, _, label = where.rpartition(">")
    return {"label": label.strip(), "parent": parent.strip(), "url": url.strip()}


class SkipArgs(BaseModel):
    label: str = Field(description="The navigation item, as in the map.")
    reason: str = Field(description="Why it cannot or should not be explored.")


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
            found = findings.add(
                task_id=ctx.task_id,
                title=a.title,
                severity=a.severity,
                description=a.description,
                expected=a.expected,
                actual=a.actual,
                url=where,
                evidence_ids=[*ids[1:], *cited] or ids,
            )
            if a.same_as.strip():
                with contextlib.suppress(NotFoundError):  # a code the model made up
                    findings.merge(found.id, a.same_as)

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
        knowledge.tick(flow.module, task_id=ctx.task_id)
        done, total = knowledge.progress()
        if total:
            return ToolOutput(
                observation=f"Workflow of {flow.module} saved and ticked off the map "
                f"({done} of {total} explored)."
            )
        flows = [f.module for f in knowledge.workflows()]
        return ToolOutput(
            observation=f"Workflow of {flow.module} saved. Documented so far: "
            f"{', '.join(flows)}. Go on with the next module."
        )

    def save_navigation(a: NavigationArgs, _ctx: ToolContext) -> ToolOutput:
        items = knowledge.save_navigation(
            [NavItem(label=i.label, parent=i.parent, url=i.url) for i in a.items]
        )
        if not items:
            return ToolOutput(observation="No items given; nothing saved.", ok=False)
        listing = "; ".join(f"{i.seq}. {i.path}" for i in items[:60])
        return ToolOutput(observation=f"Navigation map saved, {len(items)} items: {listing}")

    def skip_item(a: SkipArgs, ctx: ToolContext) -> ToolOutput:
        item = knowledge.tick(a.label, NavStatus.SKIPPED, a.reason, ctx.task_id)
        if item is None:
            return ToolOutput(observation=f"{a.label} is not in the navigation map.", ok=False)
        return ToolOutput(observation=f"{item.path} skipped: {a.reason}")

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
            "save_navigation",
            "Save the app's navigation map: every menu item in the order the app shows "
            "it, sub-menu items with their parent. Exploring then follows this order.",
            NavigationArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:knowledge",
            save_navigation,
        ),
        ToolSpec(
            "skip_menu_item",
            "Mark a navigation item as not explorable (it will not open, it only logs out, "
            "or it leaves the app), with the reason.",
            SkipArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:knowledge",
            skip_item,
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
