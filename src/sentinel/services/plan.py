"""A plan that is talked about before anything runs, then done part by part (ADR-058).

The model writes the parts; everything else is code: when it starts, which part is next,
what is kept and what the report at the end says. The plan is a file in the project's own
folder, so it goes on after Esc, a closed window or a model that stopped answering.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ValidationError

_NAME = "current-plan.json"
MAX_PARTS = 8

PART_PROMPT = """This is part {n} of {total} of a plan the person agreed to.
The goal of the whole plan: {goal}
Do this part now, and only this part: {what}

What the parts before it gave:
{before}

The person's own words were: "{said}". Those words are the limit.
The browser starts fresh for every part (the login is kept): go to the place first. Do not
do the other parts. If this part cannot be done, say what stops it."""


class PartState(StrEnum):
    WAITING = "waiting"
    PASSED = "passed"
    PROBLEMS = "problems"  # done, and something is wrong in the app
    STUCK = "not finished"


class PlanPart(BaseModel):
    what: str
    state: PartState = PartState.WAITING
    result: str = ""
    task_id: str = ""

    @property
    def open(self) -> bool:
        return self.state in (PartState.WAITING, PartState.STUCK)


class WorkPlan(BaseModel):
    goal: str
    parts: list[PlanPart]
    role: str = ""
    leave_out: str = ""
    assume: str = ""  # what was not said and is taken for granted
    said: str = ""  # the person's words that asked for it: the limit of every part
    started: bool = False

    @property
    def left(self) -> int:
        return sum(p.open for p in self.parts)

    def proposal(self) -> str:
        """The plan as it is shown to talk about."""
        who = f" (as {self.role})" if self.role else ""
        lines = [f"Here is my plan{who}: {self.goal}", ""]
        lines += [f"{i}. {p.what}" for i, p in enumerate(self.parts, 1)]
        if self.leave_out or self.assume:
            lines.append("")
        if self.leave_out:
            lines.append(f"I leave out: {self.leave_out}")
        if self.assume:
            lines.append(f"I assume: {self.assume}")
        return "\n".join([*lines, "", 'Say "go" to start, or tell me what to change.'])

    def progress(self) -> str:
        """Every part with how it went."""
        lines: list[str] = []
        for i, p in enumerate(self.parts, 1):
            lines.append(f"{i}. {p.what.rstrip('.')}: {p.state.value}")
            if p.result:
                lines.append(f"   {p.result}")
        return "\n".join(lines)

    def for_model(self) -> str:
        state = "started" if self.started else "waiting for the person's go"
        extra = "".join(
            f"\n{name}: {value}"
            for name, value in (("Leave out", self.leave_out), ("Assumed", self.assume))
            if value
        )
        return f"{self.goal} ({state})\n{self.progress()}{extra}"


def make_plan(
    goal: str, steps: Sequence[str], *, role: str, leave_out: str, assume: str, said: str
) -> WorkPlan:
    parts = [PlanPart(what=" ".join(s.split())) for s in steps if s.strip()][:MAX_PARTS]
    return WorkPlan(
        goal=goal.strip() or "do what you asked",
        parts=parts,
        role=role,
        leave_out=leave_out.strip(),
        assume=assume.strip(),
        said=" ".join(said.split()),
    )


def save_plan(root: Path, plan: WorkPlan) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / _NAME).write_text(plan.model_dump_json(indent=1), encoding="utf-8")


def load_plan(root: Path) -> WorkPlan | None:
    try:
        return WorkPlan.model_validate_json((root / _NAME).read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


def drop_plan(root: Path) -> None:
    (root / _NAME).unlink(missing_ok=True)


# -- what a message says about the plan --------------------------------------------------
_THE_PLAN = r"(?:the|this|that|your|our|my)\s+(?:work\s+)?plan"
_GO_ON = re.compile(
    rf"^\W*(?:please\s+|pls\s+)?(?:continue|resume|go\s+on|carry\s+on|start|run|do|finish)\s+"
    rf"(?:with\s+)?{_THE_PLAN}\W*$",
    re.IGNORECASE,
)
_SHOW = re.compile(
    rf"^\W*(?:(?:please\s+)?(?:show|read)(?:\s+me)?\s+{_THE_PLAN}|what(?:'?s|\s+is|\s+was)\s+{_THE_PLAN}"
    rf"|how\s+far\s+(?:is|are)\s+(?:{_THE_PLAN}|you|we))(?:\s+again)?\W*$",
    re.IGNORECASE,
)
_DROP = re.compile(
    rf"^\W*(?:drop|cancel|forget|delete|scrap|stop)\s+{_THE_PLAN}\W*$", re.IGNORECASE
)
# Only while a plan waits. A bare "ok" or "yes" is not here: after some talk it may answer
# something else, and starting work by mistake is worse than being asked once more.
_GO = re.compile(
    r"^\W*(?:(?:yes|yeah|ok(?:ay)?|sure|perfect|great|good|looks?\s+good|sounds?\s+good|fine|"
    r"i\s+agree|agreed|please|now|then|and|so|let'?s)\W+)*"
    r"(?:go(?:\s+(?:ahead|for\s+it))?|start(?:\s+(?:it|now))?|do\s+it|run\s+it|begin|proceed|"
    r"looks?\s+good|sounds?\s+good|agreed|i\s+agree|perfect)(?:\W+(?:now|please|then))*\W*$",
    re.IGNORECASE,
)
_CHANGE = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|yes|good|no|please|but|and)\W+)*(?:add|also|skip|remove|drop|leave\s+out|"
    r"without|instead|change|swap|replace|move|put|only|don'?t|do\s+not|not|include|exclude|"
    r"no\s+need|make|use|split|merge)\b|\b(?:part|step|plan|point)s?\b",
    re.IGNORECASE,
)


def plan_said(text: str, *, waiting: bool) -> str:
    """The /plan command a message means, or "". ``waiting``: a plan was just proposed."""
    text = text.strip()
    if _GO_ON.match(text) or (waiting and _GO.match(text)):
        return "/plan go"
    if _SHOW.match(text):
        return "/plan"
    return "/plan drop" if _DROP.match(text) else ""


def changes_plan(text: str) -> bool:
    """While a plan waits: a message that changes it, not a new thing to do."""
    return not text.startswith("/") and bool(_CHANGE.search(text))
