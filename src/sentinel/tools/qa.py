"""Tools for the QA workflow: write test cases (Design) and report a case's result."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from sentinel.history.cases import CaseStore, Priority, RunStatus
from sentinel.policy.engine import Permission
from sentinel.tools.contract import ToolContext, ToolOutput, ToolSpec


class CaseArgs(BaseModel):
    scenario: str = Field(
        default="", description="The test scenario this case belongs to, e.g. 'Checkout form'."
    )
    title: str = Field(description="What the case checks, e.g. 'Wrong password shows an error'.")
    priority: Priority = Field(
        description="high for core flows and money/security, else medium/low."
    )
    steps: list[str] = Field(description="Short, concrete steps a tester can follow.", min_length=1)
    expected: str = Field(description="The observable expected result.")
    preconditions: str = Field(default="", description="State needed before step 1.")
    data: str = Field(default="", description="Test data to use. Test data only, never real data.")

    @field_validator("steps", mode="before")
    @classmethod
    def _split_steps(cls, value: object) -> object:
        """Models often send the steps as one numbered block of text: split it."""
        if isinstance(value, str):
            lines = [re.sub(r"^\s*(?:\d+[.)]|[-*])\s*", "", ln) for ln in value.splitlines()]
            return [ln.strip() for ln in lines if ln.strip()]
        return value


class ResultArgs(BaseModel):
    status: Literal["passed", "failed", "blocked"] = Field(
        description="passed: expected result seen. failed: something else happened. "
        "blocked: the steps could not be carried out."
    )
    actual: str = Field(description="What actually happened. Quote error text exactly.")
    evidence_ids: list[str] = Field(default_factory=list[str], description="Evidence IDs seen.")


def design_tools(cases: CaseStore, area: str) -> list[ToolSpec]:
    def save(a: CaseArgs, ctx: ToolContext) -> ToolOutput:
        case = cases.add(
            title=a.title,
            area=area,
            priority=a.priority,
            steps=a.steps,
            expected=a.expected,
            preconditions=a.preconditions,
            data=a.data,
            source_task=ctx.task_id,
            scenario=a.scenario,
        )
        return ToolOutput(observation=f"Saved {case.id} (draft): {case.title}")

    return [
        ToolSpec(
            "save_test_case",
            "Save one test case for this area as a draft. A person reviews drafts before "
            "they run. Do not execute cases while designing.",
            CaseArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:cases",
            save,
        )
    ]


@dataclass
class CaseOutcome:
    """Filled by ``case_result`` during a case run; read by the QA service afterwards."""

    status: RunStatus | None = None
    actual: str = ""
    evidence_ids: list[str] = field(default_factory=list[str])


def result_tools(outcome: CaseOutcome) -> list[ToolSpec]:
    def report(a: ResultArgs, _ctx: ToolContext) -> ToolOutput:
        outcome.status = RunStatus(a.status)
        outcome.actual = a.actual
        outcome.evidence_ids = [i for i in a.evidence_ids if i.startswith("ev_")]

        def shown(ids: list[str]) -> None:
            outcome.evidence_ids += ids[1:]  # the screen as it was at the result

        return ToolOutput(
            observation=f"Case result saved: {a.status}. Now call finish.", on_stored=shown
        )

    return [
        ToolSpec(
            "case_result",
            "Report this test case's result (passed, failed or blocked) once, before finish. "
            "For a failure also call record_finding.",
            ResultArgs,
            Permission.OBSERVE,
            lambda _a: "sentinel:cases",
            report,
            picture=True,
        )
    ]
