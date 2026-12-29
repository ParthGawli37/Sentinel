"""Built-in tools for the week-one slice."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field, HttpUrl

from sentinel.adapters.api.http import HttpAdapter
from sentinel.policy.engine import Permission
from sentinel.policy.risk import assess_url
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec

FINISH = "finish"
_TEXT_TYPES = ("text/", "application/json", "application/xml", "application/javascript")


class HttpGetArgs(BaseModel):
    url: HttpUrl = Field(description="Absolute http(s) URL to fetch.")


class FinishArgs(BaseModel):
    summary: str = Field(description="What was done and what was found, in plain language.")
    passed: bool = Field(description="True if everything checked worked as expected.")


def http_get_tool(adapter: HttpAdapter) -> ToolSpec:
    def handle(args: HttpGetArgs, ctx: ToolContext) -> ToolOutput:
        result = adapter.get(str(args.url))
        ctype = result.headers.get("content-type", "application/octet-stream")
        text = (
            result.body.decode("utf-8", "replace")
            if ctype.startswith(_TEXT_TYPES)
            else f"<{len(result.body)} bytes of {ctype}>"
        )
        observation = (
            f"GET {result.url} -> HTTP {result.status} in {result.elapsed_ms} ms\n"
            f"content-type: {ctype}\n\n{text[:3000]}"
        )
        return ToolOutput(
            observation=observation,
            ok=result.status < 400,
            artifacts=[
                Artifact(
                    kind="http_response",
                    media_type=ctype.split(";")[0].strip() or "application/octet-stream",
                    data=result.body,
                    note=f"GET {result.url} -> {result.status}",
                )
            ],
        )

    return ToolSpec(
        name="http_get",
        description="Fetch a URL with HTTP GET and return status, content type and body text.",
        input_model=HttpGetArgs,
        permission=Permission.READ,
        target=lambda a: str(a.url),
        handler=handle,
        risk=lambda a: assess_url(str(a.url)),
    )


class AskPersonArgs(BaseModel):
    question: str = Field(
        description="One short question in plain words, with the choices you see when there "
        "are some: Which society should I use: Green Park or QA Test?"
    )


def ask_person_tool(ask: Callable[[str], str | None]) -> ToolSpec:
    """The work can ask its person something and go on with the answer (ADR-061)."""

    def handle(args: AskPersonArgs, ctx: ToolContext) -> ToolOutput:
        answer = (ask(args.question) or "").strip()
        if answer:
            return ToolOutput(observation=f"The person answered: {answer}")
        return ToolOutput(
            observation="The person gave no answer. Choose the safest way yourself, say in the "
            "summary what you chose, and do not ask this again."
        )

    return ToolSpec(
        name="ask_person",
        description="Ask the person one short question and wait for the answer. Only when you "
        "are stuck on something they alone know or may decide.",
        input_model=AskPersonArgs,
        permission=Permission.OBSERVE,
        target=lambda _a: "sentinel:person",
        handler=handle,
    )


def finish_tool() -> ToolSpec:
    def handle(args: FinishArgs, ctx: ToolContext) -> ToolOutput:
        verdict = "passed" if args.passed else "found problems"
        return ToolOutput(observation=f"Task {verdict}: {args.summary}")

    return ToolSpec(
        name=FINISH,
        description="Call once when the task is complete, with a summary and a pass/fail verdict.",
        input_model=FinishArgs,
        permission=Permission.OBSERVE,
        target=lambda _a: "sentinel:task",
        handler=handle,
    )
