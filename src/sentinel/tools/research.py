"""The web search tool (ADR-042): read-only, reached only through the tool pipeline."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field

from sentinel.policy.engine import Permission
from sentinel.tools.contract import ToolContext, ToolOutput, ToolSpec

WEB_SEARCH = "web_search"


class WebSearchArgs(BaseModel):
    question: str = Field(min_length=3, max_length=600, description="What to find out online.")


def web_search_tool(search: Callable[[str], str]) -> ToolSpec:
    def handle(args: WebSearchArgs, ctx: ToolContext) -> ToolOutput:
        return ToolOutput(observation=search(args.question))

    return ToolSpec(
        name=WEB_SEARCH,
        description="Search the public web and return what was found, with its sources.",
        input_model=WebSearchArgs,
        permission=Permission.READ,
        target=lambda _a: "the public web",
        handler=handle,
    )
