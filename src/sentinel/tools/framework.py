"""The one tool that starts the person's own test framework (ADR-051).

A whole suite is one action for the policy: Sentinel cannot see the clicks inside it, so
it needs Execute on the site the framework is set up for, asked for the whole run.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field

from sentinel.adapters.frameworks.maven_testng import MavenRun
from sentinel.policy.engine import Permission
from sentinel.runtime.cancellation import CancellationToken
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec


class SuiteArgs(BaseModel):
    suite: str = Field(description="The suite to run, by name.")


def framework_tool(
    *,
    target: str,
    sites: list[str],
    run: Callable[[str, CancellationToken], MavenRun],
    mask: Callable[[str], str],
    done: Callable[[MavenRun], str],
) -> ToolSpec:
    """``target``: the address the policy decides on. ``run`` starts the suite; ``done``
    reads what came back and says it in one line. ``mask`` hides logins in the evidence:
    a results file can hold the values a test was given."""

    def handler(a: SuiteArgs, ctx: ToolContext) -> ToolOutput:
        got = run(a.suite, ctx.cancel)
        artifacts = [Artifact("log", "text/plain", mask(got.log).encode(), "The runner's output")]
        if got.results_xml:
            artifacts.append(
                Artifact("test_results", "application/xml", mask(got.results_xml).encode(),
                         "TestNG results")
            )  # fmt: skip
        return ToolOutput(observation=mask(done(got)), ok=bool(got.results_xml) and not got.stopped,
                          artifacts=artifacts)  # fmt: skip

    where = ", ".join(sites)
    return ToolSpec(
        "framework_run",
        "Run a suite of the person's own test framework.",
        SuiteArgs,
        Permission.EXECUTE,
        lambda _a: target,
        handler,
        describe=lambda a: (f"Run your automation suite {a.suite}", where),
    )
