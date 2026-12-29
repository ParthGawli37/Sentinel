"""A senior QA's review of test cases before they run (ADR-019).

Two passes: fixed rules that need no model (vague steps, no real expected result,
duplicates, no negative case in a scenario, typing with no test data), then an optional
model review that suggests rewrites and the missing cases. Nothing changes until the
person picks "run with the fixes".
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import cast

from pydantic import BaseModel, Field, ValidationError

from sentinel.history.cases import Priority, TestCase

_NEGATIVE = re.compile(
    r"\b(invalid|wrong|incorrect|empty|blank|missing|without|error|fail|reject|denied|not\s|"
    r"negative|too long|too short|special char|unauthori[sz]ed|expired|duplicate|locked)\b",
    re.IGNORECASE,
)
_VAGUE_EXPECTED = re.compile(
    r"^(ok|okay|works?|working|pass(es|ed)?|success(ful)?|as expected|as described in the "
    r"steps|should work|fine|done|correct|it works|page loads?|no errors?)\.?$",
    re.IGNORECASE,
)
_VAGUE_STEP = re.compile(
    r"^(check|verify|test|validate|ensure|confirm)\s+(it|that it works|everything|all|the "
    r"(page|feature|module|functionality))\b",
    re.IGNORECASE,
)
_TYPING = re.compile(r"\b(enter|type|fill|input|key in)\b", re.IGNORECASE)
_HAS_VALUE = re.compile(
    r"[\"'\u201c\u201d\u2018\u2019]|\d|@|\b(valid|invalid|test data|e\.g\.)\b", re.IGNORECASE
)


class Issue(BaseModel):
    case_id: str  # "" for a gap in a whole scenario
    scenario: str = ""
    kind: str  # vague-steps | vague-expected | duplicate | no-negative | no-data | model
    note: str


class CaseFix(BaseModel):
    case_id: str
    title: str = ""
    steps: list[str] = Field(default_factory=list[str])
    expected: str = ""
    data: str = ""
    why: str = ""


class NewCase(BaseModel):
    scenario: str
    title: str
    steps: list[str]
    expected: str
    priority: Priority = Priority.MEDIUM
    why: str = ""


class CaseReview(BaseModel):
    issues: list[Issue] = Field(default_factory=list[Issue])
    fixes: list[CaseFix] = Field(default_factory=list[CaseFix])
    additions: list[NewCase] = Field(default_factory=list[NewCase])

    @property
    def clean(self) -> bool:
        return not (self.issues or self.fixes or self.additions)

    def lines(self, limit: int = 25) -> list[str]:
        """The review as plain lines for the chat or the terminal."""
        out: list[str] = []
        for i in self.issues[:limit]:
            where = i.case_id or f"scenario {i.scenario}"
            out.append(f"  - {where}: {i.note}")
        if len(self.issues) > limit:
            out.append(f"  ... and {len(self.issues) - limit} more")
        if self.fixes:
            out.append(f"Suggested rewrites ({len(self.fixes)}):")
            for f in self.fixes[:10]:
                change = f.expected or (f.steps[0] if f.steps else f.title)
                out.append(f"  - {f.case_id}: {f.why or 'clearer'} -> {change[:110]}")
        if self.additions:
            out.append(f"Suggested new cases ({len(self.additions)}):")
            out += [f"  + [{a.scenario}] {a.title}" for a in self.additions[:10]]
        return out


def lint_cases(cases: list[TestCase]) -> list[Issue]:
    """Weak spots any senior QA would point out, found without a model."""
    issues: list[Issue] = []
    seen: dict[str, str] = {}
    by_scenario: dict[str, list[TestCase]] = defaultdict(list)
    for c in cases:
        scenario = c.scenario or c.area or "General"
        by_scenario[scenario].append(c)
        steps = [s for s in c.steps if s.strip()]
        if len(steps) <= 1 and len(" ".join(steps).split()) < 6:
            issues.append(Issue(case_id=c.id, scenario=scenario, kind="vague-steps",
                                note="only one short step: say which page, which field, which "
                                "value and which button"))  # fmt: skip
        elif any(_VAGUE_STEP.match(s.strip()) for s in steps):
            note = "a step only says to check or verify: say what to look at"
            issues.append(Issue(case_id=c.id, scenario=scenario, kind="vague-steps", note=note))
        expected = c.expected.strip()
        if not expected or _VAGUE_EXPECTED.match(expected):
            issues.append(Issue(case_id=c.id, scenario=scenario, kind="vague-expected",
                                note=f"expected result '{expected or 'none'}' cannot fail: "
                                "name the message, page or value that proves it"))  # fmt: skip
        if (
            any(_TYPING.search(s) for s in steps)
            and not c.data.strip()
            and not any(_HAS_VALUE.search(s) for s in steps if _TYPING.search(s))
        ):
            issues.append(Issue(case_id=c.id, scenario=scenario, kind="no-data",
                                note="it types into a field but gives no test data"))  # fmt: skip
        key = " ".join((c.title + " " + " ".join(steps)).lower().split())
        if key in seen:
            issues.append(Issue(case_id=c.id, scenario=scenario, kind="duplicate",
                                note=f"same title and steps as {seen[key]}"))  # fmt: skip
        else:
            seen[key] = c.id
    for scenario, group in by_scenario.items():
        if not any(_NEGATIVE.search(f"{c.title} {c.expected} {' '.join(c.steps)}") for c in group):
            issues.append(Issue(case_id="", scenario=scenario, kind="no-negative",
                                note="only positive cases: add wrong or missing input, no "
                                "permission, or an error path"))  # fmt: skip
    return issues


REVIEW_PROMPT = """You are a senior QA lead with 10 years of experience. Review these test
cases written by a tester before they are executed. Point out weak spots (vague steps,
results that cannot fail, missing test data, duplicates, missing negative or edge cases)
and suggest fixes. Keep the tester's intent and order; do not rewrite good cases.

{method}Rule checks already found:
{issues}

Test cases (JSON):
{cases}

Reply with one JSON object only:
{{"issues": [{{"case_id": "TC-01", "note": "..."}}],
 "fixes": [{{"case_id": "TC-01", "steps": ["..."], "expected": "...", "data": "...",
            "why": "..."}}],
 "additions": [{{"scenario": "...", "title": "...", "steps": ["..."], "expected": "...",
                "priority": "high|medium|low", "why": "..."}}]}}
Only include fields you change in a fix. At most 10 fixes and 10 additions."""


def review_prompt(cases: list[TestCase], issues: list[Issue], method: str = "") -> str:
    """``method``: how good cases are written, from the playbooks (ADR-057)."""
    rows = [
        {"id": c.id, "scenario": c.scenario, "title": c.title, "steps": c.steps,
         "expected": c.expected, "data": c.data, "preconditions": c.preconditions}
        for c in cases
    ]  # fmt: skip
    found = "\n".join(f"- {i.case_id or i.scenario}: {i.note}" for i in issues) or "(none)"
    how = f"Judge them by this:\n{method}\n\n" if method else ""
    return REVIEW_PROMPT.format(method=how, issues=found, cases=json.dumps(rows, indent=1)[:12000])


_JSON = re.compile(r"\{.*\}", re.DOTALL)


def parse_review(raw: str, cases: list[TestCase]) -> CaseReview:
    """The model's review; anything unreadable or about unknown cases is dropped."""
    match = _JSON.search(raw or "")
    if not match:
        return CaseReview()
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return CaseReview()
    if not isinstance(data, dict):
        return CaseReview()
    data = cast(dict[str, object], data)
    known = {c.id for c in cases}
    review = CaseReview()
    for item in _items(data, "issues"):
        cid = str(item.get("case_id", "")).upper()
        note = str(item.get("note", "")).strip()
        if note and (cid in known or not cid):
            review.issues.append(Issue(case_id=cid, kind="model", note=note))
    for item in _items(data, "fixes")[:10]:
        try:
            fix = CaseFix.model_validate({**item, "case_id": str(item.get("case_id", "")).upper()})
        except ValidationError:
            continue
        if fix.case_id in known and (fix.steps or fix.expected or fix.title or fix.data):
            review.fixes.append(fix)
    for item in _items(data, "additions")[:10]:
        try:
            review.additions.append(NewCase.model_validate(item))
        except ValidationError:
            continue
    return review


def _items(data: dict[str, object], key: str) -> list[dict[str, object]]:
    value = data.get(key)
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, dict)]  # pyright: ignore[reportUnknownVariableType]
