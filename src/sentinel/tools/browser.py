"""Browser, finding and memory tools for web testing."""

from __future__ import annotations

from pydantic import BaseModel, Field, HttpUrl

from sentinel.adapters.browser.playwright_adapter import BrowserSession, PageState
from sentinel.policy.engine import Permission
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.workspace.knowledge import KnowledgeStore


class OpenArgs(BaseModel):
    url: HttpUrl = Field(description="Absolute URL to open in the browser.")


class ElementArgs(BaseModel):
    element: str = Field(description="Element ID from the last page state, e.g. e4.")


class FillArgs(BaseModel):
    element: str = Field(description="Element ID of an input, e.g. e2.")
    text: str = Field(description="Text to type. Use only test data, never real personal data.")


class KeyArgs(BaseModel):
    key: str = Field(description="Key to press, e.g. Enter or Tab.")


class NoArgs(BaseModel):
    pass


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


def browser_tools(
    session: BrowserSession, knowledge: KnowledgeStore, findings: FindingStore
) -> list[ToolSpec]:
    def page_output(state: PageState, ctx: ToolContext, note: str) -> ToolOutput:
        knowledge.record_page(
            url=state.url,
            title=state.title,
            task_id=ctx.task_id,
            elements=[e.describe() for e in state.elements],
        )
        shot = session.screenshot()
        problems = bool(state.console_errors) or (state.status or 200) >= 400
        return ToolOutput(
            observation=state.summary(),
            ok=not problems,
            artifacts=[
                Artifact("screenshot", "image/png", shot, f"{note}: {state.url}"),
                Artifact(
                    "page_state",
                    "application/json",
                    state.model_dump_json(indent=2).encode(),
                    f"page state: {state.url}",
                ),
            ],
        )

    def open_(a: OpenArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.goto(str(a.url)), ctx, "opened")

    def click(a: ElementArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.click(a.element), ctx, f"clicked {a.element}")

    def fill(a: FillArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.fill(a.element, a.text), ctx, f"typed into {a.element}")

    def press(a: KeyArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.press(a.key), ctx, f"pressed {a.key}")

    def read(_a: NoArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.read(), ctx, "read")

    def record(a: FindingArgs, ctx: ToolContext) -> ToolOutput:
        url = session.current_url
        artifacts = (
            [Artifact("screenshot", "image/png", session.screenshot(), f"finding: {a.title}")]
            if url
            else []
        )

        def link(ids: list[str]) -> None:
            cited = [i for i in a.evidence_ids if i.startswith("ev_")]
            findings.add(
                task_id=ctx.task_id,
                title=a.title,
                severity=a.severity,
                description=a.description,
                expected=a.expected,
                actual=a.actual,
                url=url,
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

    def here(_a: object) -> str:
        return session.current_url or "sentinel:browser"

    return [
        ToolSpec(
            "browser_open",
            "Open a URL in the browser. Returns title, status, errors, elements (e1, e2...) "
            "and visible text. A screenshot is saved as evidence.",
            OpenArgs,
            Permission.READ,
            lambda a: str(a.url),
            open_,
        ),
        ToolSpec(
            "browser_click",
            "Click an element by its ID from the latest page state.",
            ElementArgs,
            Permission.EXECUTE,
            here,
            click,
        ),
        ToolSpec(
            "browser_type",
            "Type text into an input element by its ID.",
            FillArgs,
            Permission.EXECUTE,
            here,
            fill,
        ),
        ToolSpec(
            "browser_press",
            "Press a keyboard key on the current page.",
            KeyArgs,
            Permission.EXECUTE,
            here,
            press,
        ),
        ToolSpec(
            "browser_read",
            "Re-read the current page state without acting.",
            NoArgs,
            Permission.READ,
            here,
            read,
        ),
        ToolSpec(
            "record_finding",
            "Record a bug or problem you observed, citing evidence IDs. A screenshot of the "
            "current page is attached automatically. Findings start as unverified.",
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
