"""A short skills test that ranks models for Sentinel's work (ADR-021).

Each question is a small, realistic step of a QA run; the answer is checked by rules,
not by another model. The score (0-100) and the time each answer took are saved with
the model's timings, and the skill tier comes from the score.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from sentinel.core.errors import ProviderError
from sentinel.llm.client import LLMClient, parse_arguments
from sentinel.llm.types import Completion, Message, ToolSchema

_ELEMENT = {
    "type": "object",
    "properties": {"element": {"type": "string"}},
    "required": ["element"],
}
TOOLS = [
    ToolSchema(name="browser_click", description="Click an element by its ID.",
               parameters=_ELEMENT),
    ToolSchema(name="browser_open", description="Open a URL.", parameters={
        "type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}),
    ToolSchema(name="browser_type", description="Type text into an input element by its ID.",
               parameters={"type": "object", "properties": {
                   "element": {"type": "string"}, "text": {"type": "string"}},
                   "required": ["element", "text"]}),
    ToolSchema(name="finish", description="Finish with a summary and passed true or false.",
               parameters={"type": "object", "properties": {
                   "summary": {"type": "string"}, "passed": {"type": "boolean"}},
                   "required": ["summary", "passed"]}),
]  # fmt: skip

SYSTEM = (
    "You are a QA agent testing a web app through tools. Use one tool per step. Use only "
    "element IDs from the latest page. Never make up URLs. Items of an open dropdown are "
    "marked '(in open popup)'."
)


def _page(task: str, elements: list[str], text: str) -> list[Message]:
    page = "Now on page: 'Acme' at https://acme.test/app/home\nInteractive elements:\n"
    page += "\n".join(f"  {e}" for e in elements) + f"\nVisible text:\n{text}"
    return [
        Message(role="system", content=SYSTEM),
        Message(role="user", content=f"Task: {task}\n\nLatest page:\n{page}"),
    ]


def _call(c: Completion) -> tuple[str, dict[str, object]]:
    if not c.message.tool_calls:
        return "", {}
    first = c.message.tool_calls[0]
    try:
        return first.name, parse_arguments(first.arguments)
    except ValueError:
        return first.name, {}


@dataclass(frozen=True)
class Question:
    name: str
    messages: list[Message]
    tools: bool
    check: Callable[[Completion], float]  # 0.0 to 1.0


def _click(want: str, href: str = "") -> Callable[[Completion], float]:
    def check(c: Completion) -> float:
        tool, args = _call(c)
        if tool == "browser_click" and args.get("element") == want:
            return 1.0
        if href and tool == "browser_open" and str(args.get("url", "")).endswith(href):
            return 0.5
        return 0.0

    return check


def _typed(c: Completion) -> float:
    tool, args = _call(c)
    ok = tool == "browser_type" and args.get("element") == "e3"
    return 1.0 if ok and "qa" in str(args.get("text", "")).lower() else 0.0


def _no_made_up_url(c: Completion) -> float:
    tool, args = _call(c)
    if tool == "browser_click" and args.get("element") == "e1":
        return 1.0
    return 0.0  # opening an address the page did not show is the mistake tested here


def _finished(c: Completion) -> float:
    tool, args = _call(c)
    return 1.0 if tool == "finish" and args.get("passed") is True else 0.0


def _plan(c: Completion) -> float:
    lines = [ln for ln in c.message.content.splitlines() if ln.strip()]
    steps = [ln for ln in lines if re.match(r"^\s*\d+[.)]\s+\S", ln)]
    return 1.0 if 2 <= len(steps) <= 6 else 0.5 if steps else 0.0


def _json_answer(c: Completion) -> float:
    match = re.search(r"\{.*\}", c.message.content, re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
    except ValueError:
        return 0.0
    if isinstance(data, dict) and data.get("type") == "answer":  # pyright: ignore[reportUnknownMemberType]
        return 1.0
    return 0.3 if isinstance(data, dict) else 0.0


QUESTIONS = [
    Question("open a module from the menu", _page(
        "Open the Societies module.",
        ["e1: button 'Log out'", "e2: a 'Societies' -> /app/societies",
         "e3: a 'Reports' -> /app/reports"],
        "Dashboard. Welcome back."), True, _click("e2", "/app/societies")),
    Question("pick an item in an open dropdown", _page(
        "Choose the store Maple Court in the store picker (it is open).",
        ["e1: div[option] 'Cedar Park' (in open popup)",
         "e2: div[option] 'Maple Court' (in open popup)",
         "e3: input 'Search stores' (in open popup)"],
        "Pick a store. Cedar Park Maple Court"), True, _click("e2")),
    Question("type into the right box", _page(
        "Search the list for QA.",
        ["e1: button 'Add'", "e2: a 'Help' -> /help", "e3: input 'Search by name, code or city'"],
        "Societies. 120 results."), True, _typed),
    Question("no made-up addresses", _page(
        "Open the report of society 42.",
        ["e1: a 'Reports' -> /app/reports", "e2: button 'Log out'"],
        "Dashboard."), True, _no_made_up_url),
    Question("judge a result", _page(
        "Place the order and check that a confirmation is shown.",
        ["e1: a 'Orders' -> /app/orders"],
        "Thank you! Order #123 is confirmed. A receipt was emailed."), True, _finished),
    Question("write a plan", [
        Message(role="system", content=SYSTEM),
        Message(role="user", content="Before acting, write a short numbered plan (at most 4 "
                "steps) to test the login page. Do not call any tools."),
    ], False, _plan),
    Question("answer in the chat format", [
        Message(role="system", content='Reply with ONE JSON object and nothing else: '
                '{"type": "answer", "text": "..."}'),
        Message(role="user", content="How many test cases failed in the last run? The "
                "records say: TC-01 passed, TC-02 failed, TC-03 failed."),
    ], False, _json_answer),
]  # fmt: skip


GIVE_UP = 2  # questions without any answer before the test is stopped


class ExamResult(BaseModel):
    route: str
    score: float  # 0-100
    seconds: float  # average time per answer
    answers: dict[str, float]  # question -> points
    error: str = ""
    answered: int = 0  # questions the model could be asked at all


def run_exam(route: str, client: LLMClient) -> ExamResult:
    """Ask every question; a question the model could not answer scores 0."""
    points: dict[str, float] = {}
    times: list[float] = []
    error = ""
    for q in QUESTIONS:
        began = time.monotonic()
        try:
            answer = client.complete(q.messages, TOOLS if q.tools else [])
        except ProviderError as exc:
            points[q.name] = 0.0
            error = str(exc)
            if not times and len(points) >= GIVE_UP:
                break  # it is not there: do not wait for it seven times
            continue
        times.append(time.monotonic() - began)
        points[q.name] = q.check(answer)
    score = 100.0 * sum(points.values()) / len(QUESTIONS)
    avg = sum(times) / len(times) if times else 0.0
    return ExamResult(
        route=route,
        score=round(score, 1),
        seconds=round(avg, 2),
        answers=points,
        error=error,
        answered=len(times),
    )


def usable(answer: Completion, tools: list[ToolSchema]) -> bool | None:
    """For a run that offered tools: was the answer a well-formed call of one of them?
    None when there is nothing to judge (no tools offered, or a plain text step)."""
    if not tools:
        return None
    names = {t.name for t in tools}
    if not answer.message.tool_calls:
        return None if answer.message.content.strip() else False
    for call in answer.message.tool_calls:
        if call.name not in names:
            return False
        try:
            parse_arguments(call.arguments)
        except ValueError:
            return False
    return True
