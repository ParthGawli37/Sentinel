"""Sentinel CLI. Commands only parse arguments, call one service and render (ADR-001)."""

from __future__ import annotations

import atexit
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated

import typer
from prompt_toolkit import PromptSession
from prompt_toolkit.application.current import get_app
from prompt_toolkit.auto_suggest import AutoSuggest, Suggestion
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.markup import escape as escape_markup

from sentinel import __version__
from sentinel.core.errors import SentinelError
from sentinel.history.cases import CaseStatus, ChatMessage, TestCase
from sentinel.history.suites import Suite
from sentinel.interfaces.cli import logo, look
from sentinel.interfaces.cli.look import WORKING, speaker
from sentinel.interfaces.cli.ports import (
    ASKING,
    DETAILS,
    ConsoleApprovalPort,
    ConsoleProgressSink,
)
from sentinel.interfaces.cli.typed import CopyKey, typed
from sentinel.interfaces.cli.writer import AnswerWriter
from sentinel.llm.providers import get_provider
from sentinel.policy import EnvClass, Permission
from sentinel.reporting import Verification
from sentinel.runtime.cancellation import CancellationToken
from sentinel.runtime.quiet_keys import no_ctrl_c
from sentinel.services import (
    CheckStatus,
    DoctorService,
    LogView,
    Services,
    build_services,
)
from sentinel.services.auto import summary as auto_summary
from sentinel.services.automation import AutomationResult
from sentinel.services.chat import (
    ChatOption,
    ChatReply,
    ChatSession,
    Turn,
    command_hints,
    mask_inline_login,
    parse_inline_login,
    split_pick,
)
from sentinel.services.providers import hide_keys, provider_name, typed_keys
from sentinel.services.qa import QaRunResult
from sentinel.services.settings_mode import Switch
from sentinel.services.typeahead import TypeAhead
from sentinel.services.typed_login import mask_typed_password
from sentinel.services.view import Standing, View

log = logging.getLogger("sentinel.cli")

app = typer.Typer(
    name="sentinel",
    help="Sentinel: a local, terminal-first QA agent.",
    add_completion=False,
    pretty_exceptions_enable=False,
)
project_app = typer.Typer(help="Create and inspect projects (one per app under test).")
models_app = typer.Typer(help="Find models and choose which ones Sentinel uses.")
keys_app = typer.Typer(help="Store API keys in the OS keyring (Windows Credential Manager).")
findings_app = typer.Typer(help="Review findings: list, verify or reject.")
knowledge_app = typer.Typer(help="What Sentinel has learned about an app.")
schedule_app = typer.Typer(help="Recurring tasks that `sentinel watch` runs unattended.")
qa_app = typer.Typer(help="QA workflow: design test cases, run them, re-check failures, report.")
cases_app = typer.Typer(help="Review test cases: list, show, approve, retire, edit, export.")
suite_app = typer.Typer(help="Test suites: lock approved cases in order, run all or part.")
app.add_typer(project_app, name="project")
app.add_typer(models_app, name="models")
app.add_typer(keys_app, name="keys")
app.add_typer(findings_app, name="findings")
app.add_typer(knowledge_app, name="knowledge")
app.add_typer(schedule_app, name="schedule")
app.add_typer(qa_app, name="qa")
app.add_typer(cases_app, name="cases")
app.add_typer(suite_app, name="suite")
automation_app = typer.Typer(
    help="Your own test framework (Java, Maven, TestNG): run it, no model."
)
app.add_typer(automation_app, name="automation")
look.wake_colours()
# No emoji: model names like "nim:a:b" are not emoji codes.
console = Console(emoji=False, highlight=False, theme=look.THEME)

_STYLE = {CheckStatus.OK: "green", CheckStatus.WARN: "yellow", CheckStatus.MISSING: "red"}
ProjectOpt = Annotated[str, typer.Option("--project", "-p", help="Project name.")]


def _services(headless: bool | None = None, *, unattended: bool = False) -> Services:
    """``headless`` None follows the saved /browser setting."""
    services = build_services(headless=headless, unattended=unattended)
    atexit.register(services.devices.close)  # the phone it opened closes with it (ADR-048)
    return services


def _fail(exc: SentinelError) -> typer.Exit:
    console.print(f"[red]Error:[/] {exc}")
    return typer.Exit(code=2)


AllowOpt = Annotated[
    list[Permission] | None,
    typer.Option(help="Grant a permission for this run (repeatable)."),
]
HeadedOpt = Annotated[bool, typer.Option(help="Show the browser window.")]


ESC = "\x1b"
STOP_HINT = ("Esc" if sys.platform == "win32" else "Ctrl+C") + " stops"
STEER_HINT = "Type to steer me  " + STOP_HINT if sys.platform == "win32" else STOP_HINT


TYPED_AHEAD: list[str] = []  # what the person typed while a run worked (ADR-040)


def _keys_during_run() -> str:
    """Windows: "esc" when Esc was pressed during a run, "said" when the person finished a
    line, "typed" while they are typing it (kept in TYPED_AHEAD), else "". While a
    question is on screen the keys are left alone."""
    if sys.platform != "win32" or ASKING.is_set():
        return ""
    import msvcrt

    got = ""
    while msvcrt.kbhit():
        key = msvcrt.getwch()
        if key in "\r\n" and _more_keys(msvcrt.kbhit):  # inside pasted text, not its end
            TYPED_AHEAD.append("\n")
            got = "typed"
            continue
        got = _take_key(key) or got
        if got in ("esc", "said"):
            break
    return got


def _more_keys(waiting: Callable[[], bool]) -> bool:
    """Whether more keys follow at once: pasted text comes in one go, a person does not."""
    if not waiting():
        time.sleep(0.03)
    return bool(waiting())


def _take_key(key: str) -> str:
    if key == ESC:
        return "esc"
    if key in ("\x00", "\xe0"):  # arrows and function keys come as two codes: skip
        return ""
    if key in "\r\n":
        return "said" if "".join(TYPED_AHEAD).strip() else ""
    if key == "\b":
        if TYPED_AHEAD:
            TYPED_AHEAD.pop()
        return "typed"
    if key.isprintable():
        TYPED_AHEAD.append(key)
        return "typed"
    return ""


def _esc_pressed() -> bool:
    return _keys_during_run() == "esc"


@contextmanager
def _ctrl_c_copies() -> Iterator[None]:
    """At a Windows keyboard Ctrl+C is for copying and never stops or closes anything
    (ADR-063): Esc and "stop" do. Elsewhere it stays the key that stops a run."""
    if not sys.stdin.isatty():
        yield
        return
    with no_ctrl_c():
        yield


def _background[T](
    work: Callable[[CancellationToken], T],
    *,
    cancel: CancellationToken | None = None,
    overhear: Callable[[str], str] | None = None,
) -> T:
    """Run ``work`` in a thread. Esc (Windows) or Ctrl+C (elsewhere) stops it: at once while a model
    is thinking, else after the current step. ``overhear`` gets each line the person types
    meanwhile and returns what to tell them (ADR-061); without it the line waits for the
    next prompt."""
    cancel = cancel or CancellationToken()
    outcome: list[T | SentinelError] = []

    def target() -> None:
        try:
            outcome.append(work(cancel))
        except SentinelError as exc:
            outcome.append(exc)
        except Exception as exc:  # never lose the chat to an unexpected error in a run
            log.exception("Unexpected error in a run")
            outcome.append(
                SentinelError(
                    f"Something went wrong inside Sentinel ({type(exc).__name__}). "
                    'The details are in the log: say "show me the logs".'
                )
            )
        except BaseException:  # the browser went away in the middle of a step
            log.exception("A run broke off")

    done = threading.Event()

    def until_done() -> None:
        try:
            target()
        finally:
            done.set()

    # Not worker.join(): on Python 3.12, Ctrl+C during a join marks the thread as ended while
    # it goes on, so the run kept writing over the prompt of the next message (28 Dec).
    worker = threading.Thread(target=until_done, daemon=True)
    with _ctrl_c_copies(), WORKING.on(console, STEER_HINT if overhear else STOP_HINT):
        worker.start()
        if sys.platform == "win32" and not WORKING.shown:
            console.print("[dim]Esc: stop after this step.[/]")
        try:
            while not done.wait(0.1):
                key = "" if cancel.cancelled else _keys_during_run()
                if key == "esc":
                    console.print("[yellow]Stopping...[/]")
                    WORKING.stopping = True
                    cancel.cancel("stopped by a person (Esc)")
                elif key == "said" and overhear is not None:
                    said = "".join(TYPED_AHEAD).strip()
                    TYPED_AHEAD.clear()
                    console.print(f"{speaker('you')} {escape_markup(_masked(said))}")
                    if note := overhear(said):
                        console.print(f"[yellow]{escape_markup(note)}[/]")
                    WORKING.stopping = cancel.cancelled
                if overhear is not None:
                    WORKING.typing = _masked(" ".join("".join(TYPED_AHEAD).split("\n")))
        except KeyboardInterrupt:
            if not ASKING.is_set():  # at a question Ctrl+C is the answer no
                console.print("[yellow]Stopping... (Ctrl+C again to quit)[/]")
            WORKING.stopping = True
            cancel.cancel("stopped by a person (Ctrl+C)")
            while not done.wait(0.1):  # short waits: Windows hears Ctrl+C only between them
                pass
    if not outcome:
        raise typer.Exit(code=2)
    result = outcome[0]
    if isinstance(result, SentinelError):
        raise _fail(result)
    return result


@app.command()
def version() -> None:
    """Show the Sentinel version."""
    console.print(f"sentinel {__version__}")


@app.command()
def doctor() -> None:
    """Check this machine for everything Sentinel's capabilities need."""
    report = DoctorService().check()
    table = look.table(title=f"Sentinel doctor ({report.platform})")
    for col in ("Check", "Status", "Detail", "Needed for"):
        table.add_column(col)
    for c in report.checks:
        style = _STYLE[c.status]
        table.add_row(c.name, f"[{style}]{c.status.value}[/{style}]", c.detail, c.needed_for)
    console.print(table)
    if not report.healthy:
        raise typer.Exit(code=1)


@project_app.command("create")
def project_create(
    name: str,
    url: Annotated[str | None, typer.Option(help="Main URL of the app under test.")] = None,
    env: Annotated[EnvClass, typer.Option(help="Environment class of that URL.")] = (
        EnvClass.STAGING
    ),
    description: str = "",
) -> None:
    """Create a project for one application."""
    try:
        p = _services().projects.create(name, url=url, env=env, description=description)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Created project [bold]{p.name}[/]")


@project_app.command("target")
def project_target(
    project: ProjectOpt,
    name: str,
    url: str,
    env: Annotated[EnvClass, typer.Option(help="Environment class.")] = EnvClass.STAGING,
    apk: Annotated[str | None, typer.Option(help="APK file for an android:// target.")] = None,
) -> None:
    """Add or replace a target: a web URL, or android://<package> with --apk."""
    try:
        _services().projects.add_target(project, name=name, url=url, env=env, apk=apk)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Target [bold]{name}[/] -> {url} ({env.value})")


@project_app.command("list")
def project_list() -> None:
    """List projects and their targets."""
    table = look.table("Project", "Targets")
    for p in _services().projects.list():
        targets = "\n".join(f"{t.name}: {t.url} ({t.env.value})" for t in p.targets)
        table.add_row(p.name, targets or "-")
    console.print(table)


@app.command()
def providers() -> None:
    """Show model providers and whether their API key is set."""
    table = look.table("Provider", "Key", "Endpoint")
    for p in _services().providers.status():
        key = (
            f"[green]set[/] ({p.key_source})"
            if p.configured
            else f"[red]missing[/] (sentinel keys set {p.name})"
        )
        table.add_row(p.label, key if p.key_env else "[dim]not needed[/]", p.base_url)
    console.print(table)


@keys_app.command("set")
def keys_set(
    provider: Annotated[str, typer.Argument(help="nim, groq or openrouter.")],
) -> None:
    """Save a provider's API key in the Windows Credential Manager (OS keyring)."""
    value = typer.prompt(f"Paste the {provider} API key (hidden)", hide_input=True)
    try:
        _services().providers.set_key(provider, value)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Saved the {provider} key in the OS keyring.")


@keys_app.command("list")
def keys_list() -> None:
    """Show where each provider's key comes from. Never shows the key itself."""
    table = look.table("Provider", "Key from")
    for p in _services().providers.status():
        table.add_row(p.name, p.key_source or "[red]missing[/]")
    console.print(table)


@keys_app.command("remove")
def keys_remove(provider: str) -> None:
    """Delete a provider's key from the OS keyring."""
    try:
        removed = _services().providers.remove_key(provider)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print("Removed." if removed else "No key was stored in the keyring for it.")


@models_app.command("list")
def models_list(
    provider: str,
    contains: Annotated[str, typer.Option(help="Only show IDs containing this text.")] = "",
) -> None:
    """List model IDs a provider offers."""
    try:
        ids = _services().providers.list_models(provider)
    except SentinelError as exc:
        raise _fail(exc) from exc
    for model_id in ids:
        if contains.lower() in model_id.lower():
            console.print(f"{provider}:{model_id}")


@models_app.command("use")
def models_use(
    role: Annotated[str, typer.Argument(help="planner, actor, chat or backup.")],
    routes: Annotated[
        list[str],
        typer.Argument(help="One or more provider:model, in order, separated by spaces."),
    ],
    add: Annotated[
        bool, typer.Option("--add", help="Add to the role's models instead of replacing them.")
    ] = False,
) -> None:
    """Set a role's models by hand, in order. Not needed: Sentinel picks the models itself
    (`sentinel models auto` goes back to that). This replaces the role's list, so give every
    model in one go (e.g. `models use backup nim:ID1 nim:ID2 groq:ID3`), or use --add."""
    try:
        providers = _services().providers
        saved = providers.set_routes(role, routes, add=add)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"{role}: " + " -> ".join(saved))
    for route in providers.unknown_models(saved):
        provider = route.split(":", 1)[0]
        console.print(
            f"[yellow]Warning: {route} is not in the {provider} model list. "
            f"Check the ID with `sentinel models list {provider}`.[/yellow]"
        )


@models_app.command("auto")
def models_auto() -> None:
    """Let Sentinel pick the models: it looks up what your keys offer, tests the promising
    ones and gives each kind of work the model that fits (ADR-054)."""
    providers = _services().providers
    providers.pick_for_me()
    if not providers.discover(force=True):
        console.print("No models found. Is a key saved? See `sentinel keys set nim`.")
        raise typer.Exit(code=1)
    if todo := providers.untested():
        console.print(f"Testing {len(todo)} model(s). This can take some minutes...")
        providers.tune()
    _print_models(_services())


@models_app.command("tier")
def models_tier(
    route: Annotated[str, typer.Argument(help="provider:model")],
    tier: Annotated[int, typer.Argument(help="1 = best ... 9; 0 removes the rating.")],
) -> None:
    """Override a model's measured tier (1 = best); 0 goes back to the measured one."""
    try:
        saved = _services().providers.set_tier(route, tier)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"{saved}: " + (f"tier {tier} (set by you)" if tier else "measured tier"))


@models_app.command("rank")
def models_rank() -> None:
    """Your models by skill tier (measured), with their score, speed and failure rate."""
    table = look.table("Tier", "Score", "Model", "Roles", "Start", "Slow", "Calls", "Fails")
    table.columns[2].overflow = "fold"  # show the whole model name, over two lines if needed
    secs = lambda v: f"{v:.1f} s" if v is not None else "-"  # noqa: E731
    ranked = _services().providers.rank()
    for m in ranked:
        tier = (
            (f"{m.tier} (yours)" if m.tier_source == "set by you" else str(m.tier))
            if m.tier
            else "-"
        )
        score = f"{m.score:.0f}" if m.score is not None else "-"
        table.add_row(
            tier, score, m.route, ", ".join(m.roles) or "-", secs(m.p50), secs(m.p90),
            str(m.samples), f"{m.fail_rate:.0%}",
        )  # fmt: skip
    console.print(table)
    used = [f"  {m.route}: {line}" for m in ranked if (line := m.usage_line())]
    if used:
        console.print("Token use (answers not used count as wasted; ~ = partly estimated):")
        for line in used:
            console.print(line, markup=False)
    console.print(
        "[dim]Tier 1 = best. Sentinel ranks models itself: a short skills test "
        "(`sentinel models test`), then how usable their answers are in real runs. "
        "Start / Slow = usual and slow seconds until a model begins to answer. "
        "- = not tested yet.[/]"
    )


@models_app.command("test")
def models_test(
    routes: Annotated[
        list[str] | None, typer.Argument(help="provider:model (default: all yours).")
    ] = None,
) -> None:
    """Give models Sentinel's skills test (tool use, dropdowns, no made-up URLs, plans,
    chat format) and rank them by the score."""
    console.print("Testing... (7 short questions per model)")
    try:
        results = _services().providers.test_models(routes or None)
    except SentinelError as exc:
        raise _fail(exc) from exc
    for r in sorted(results, key=lambda r: -r.score):
        if not r.answered:
            console.print(f"  {r.route}: [red]could not be reached[/] ({r.error[:120]})")
            continue
        missed = [q for q, pts in r.answers.items() if pts < 1]
        note = f"  missed: {', '.join(missed)}" if missed else ""
        console.print(
            f"  {r.route}: [bold]{r.score:.0f}[/]/100, {r.seconds:.1f} s per answer{note}"
        )
    console.print("See the ranking with `sentinel models rank`.")


@models_app.command("show")
def models_show() -> None:
    """Show the configured model chains."""
    providers = _services().providers
    for role, chain in providers.routes().items():
        console.print(f"{role}: " + (" -> ".join(chain) or "[dim](not set)[/]"))
    for role in ("planner", "actor"):
        console.print(f"[dim]{role} tries, in order: " + " -> ".join(providers.chain(role)) + "[/]")


@app.command()
def run(
    instruction: str,
    project: ProjectOpt,
    allow: Annotated[
        list[Permission] | None,
        typer.Option(help="Grant a permission for this task (repeatable)."),
    ] = None,
    no_input: Annotated[bool, typer.Option(help="Deny every approval prompt.")] = False,
    max_steps: Annotated[int, typer.Option(min=1, max=200)] = 25,
    headed: Annotated[bool, typer.Option(help="Show the browser window.")] = False,
) -> None:
    """Run a QA task: plan, act through tools, collect evidence, report."""
    services = _services(headless=False if headed else None)
    result = _background(
        lambda cancel: services.tasks.run(
            project,
            instruction,
            approvals=ConsoleApprovalPort(console, assume_no=no_input),
            sink=ConsoleProgressSink(console),
            cancel=cancel,
            grants=allow or [],
            max_steps=max_steps,
        )
    )
    colour = {"done": "green", "cancelled": "yellow"}.get(result.status.value, "red")
    verdict = "" if result.passed is None else (" PASSED" if result.passed else " FOUND ISSUES")
    console.print(
        f"\n[bold {colour}]{result.status.value.upper()}{verdict}[/] "
        f"({result.steps} steps, {result.findings} findings, task {result.task_id})\n"
        f"{result.summary}"
    )
    if result.report:
        console.print(f"\nReport: [link=file:///{result.report}]{result.report}[/link]")
    if result.status.value != "done":
        raise typer.Exit(code=1)


@app.command()
def status(project: ProjectOpt, limit: int = 20) -> None:
    """List recent tasks for a project."""
    try:
        tasks = _services().tasks.list(project, limit)
    except SentinelError as exc:
        raise _fail(exc) from exc
    table = look.table("Task", "Status", "Updated", "Instruction")
    for t in tasks:
        table.add_row(t.id, t.status.value, t.updated_at[:19], t.instruction[:60])
    console.print(table)


@app.command()
def show(task_id: str, project: ProjectOpt) -> None:
    """Show a task's plan, steps and evidence."""
    try:
        d = _services().tasks.detail(project, task_id)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"[bold]{d.task.id}[/] {d.task.status.value}: {d.task.instruction}")
    if d.task.plan:
        console.print(f"\n[bold]Plan[/]\n{d.task.plan}")
    steps = look.table("#", "Tool", "Decision", "OK", "Evidence")
    for s in d.steps:
        steps.add_row(
            str(s.seq), s.tool, s.decision, "yes" if s.ok else "no", ", ".join(s.evidence_ids)
        )
    console.print(steps)
    ev = look.table("Evidence", "Kind", "Type", "Bytes", "SHA-256")
    for e in d.evidence:
        ev.add_row(e.id, e.kind, e.media_type, str(e.size), e.sha256[:16])
    console.print(ev)
    console.print(f"\n[bold]Summary[/]\n{d.task.summary or '-'}")


@app.command()
def logs(
    task_id: Annotated[str, typer.Argument(help="A run's ID; none: Sentinel's own log.")] = "",
    project: Annotated[str, typer.Option("--project", "-p", help="Project name.")] = "",
    lines: int = 40,
) -> None:
    """Print Sentinel's own log (sentinel.log), or one run's execution log."""
    if not task_id:
        _print_log(_services().logs.view(lines))
        return
    try:
        entries = _services().tasks.log(project, task_id)
    except SentinelError as exc:
        raise _fail(exc) from exc
    for e in entries:
        console.print(f"[dim]{e['at'][11:19]}[/] {e['kind']}: {e['data'].get('message', '')}")


@app.command()
def recover(project: ProjectOpt) -> None:
    """Mark tasks left running by a crash as interrupted."""
    try:
        ids = _services().tasks.recover(project)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Marked {len(ids)} task(s) interrupted." if ids else "Nothing to recover.")


@app.command()
def report(
    task_id: str,
    project: ProjectOpt,
    pdf: Annotated[bool, typer.Option(help="Also print a PDF.")] = False,
) -> None:
    """Rebuild a task's HTML report (and optionally a PDF) from stored records."""
    try:
        files = _services().reports.build(project, task_id, pdf=pdf)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"HTML: {files.html}")
    if files.pdf:
        console.print(f"PDF:  {files.pdf}")


@app.command()
def summary(
    project: ProjectOpt,
    pdf: Annotated[bool, typer.Option(help="Also print a PDF.")] = False,
) -> None:
    """One report across all runs of a project: trends and which issues are new or open."""
    try:
        files = _services().reports.summary(project, pdf=pdf)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"HTML: {files.html}")
    if files.pdf:
        console.print(f"PDF:  {files.pdf}")


@findings_app.command("list")
def findings_list(
    project: ProjectOpt,
    task: Annotated[str | None, typer.Option(help="Only this task.")] = None,
) -> None:
    """List findings with severity and verification status."""
    try:
        items = _services().findings.list(project, task)
    except SentinelError as exc:
        raise _fail(exc) from exc
    table = look.table("Finding", "Severity", "Status", "Title", "Evidence")
    for f in items:
        table.add_row(f.code, f.severity.value, f.status.value, f.title, str(len(f.evidence_ids)))
    console.print(table)


def _set_status(project: str, finding_id: str, status: Verification, note: str) -> None:
    try:
        f = _services().findings.set_status(project, finding_id, status, note)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"{f.code}: {f.status.value}")


@findings_app.command("verify")
def findings_verify(finding_id: str, project: ProjectOpt, note: str = "") -> None:
    """Confirm a finding is real (only a person does this)."""
    _set_status(project, finding_id, Verification.VERIFIED, note)


@findings_app.command("reject")
def findings_reject(finding_id: str, project: ProjectOpt, note: str = "") -> None:
    """Mark a finding as not a real problem."""
    _set_status(project, finding_id, Verification.REJECTED, note)


@knowledge_app.command("show")
def knowledge_show(project: ProjectOpt) -> None:
    """Pages and notes Sentinel remembers for this app."""
    try:
        k = _services().knowledge.show(project)
    except SentinelError as exc:
        raise _fail(exc) from exc
    pages = look.table("Page", "Title", "Visits", "Last seen")
    for p in k.pages:
        pages.add_row(p.url, p.title, str(p.visits), p.last_seen[:19])
    console.print(pages)
    for n in k.notes:
        console.print(f"- {n.text} [dim]({n.source})[/]")


@knowledge_app.command("note")
def knowledge_note(text: str, project: ProjectOpt) -> None:
    """Add a note Sentinel will read on every future run (test accounts, quirks...)."""
    try:
        _services().knowledge.add_note(project, text)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print("Noted.")


@knowledge_app.command("forget")
def knowledge_forget(project: ProjectOpt) -> None:
    """Delete everything Sentinel learned about this app."""
    try:
        _services().knowledge.forget(project)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print("Forgotten.")


@app.command()
def devices() -> None:
    """List Android devices and emulators that ADB can see."""
    try:
        found = _services().devices.list()
    except SentinelError as exc:
        raise _fail(exc) from exc
    if not found:
        console.print(
            "No devices. Open BlueStacks (turn on ADB in its Settings > Advanced) or start "
            "an emulator in Android Studio. Or drag an APK into `sentinel`: it can set up "
            "its own Android phone."
        )
        return
    table = look.table("Serial", "State", "Model", "Emulator")
    for d in found:
        table.add_row(d.serial, d.state, d.model, "yes" if d.emulator else "no")
    console.print(table)


@schedule_app.command("add")
def schedule_add(
    instruction: str,
    project: ProjectOpt,
    every: Annotated[int, typer.Option(help="Minutes between runs (at least 5).")] = 60,
    allow: Annotated[
        list[Permission] | None,
        typer.Option(help="Permission granted to every run (repeatable)."),
    ] = None,
    max_steps: Annotated[int, typer.Option(min=1, max=200)] = 25,
) -> None:
    """Run a task every N minutes while `sentinel watch` is running."""
    try:
        s = _services().schedules.add(
            project, instruction, every_minutes=every, grants=allow or [], max_steps=max_steps
        )
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Scheduled {s.id}: every {s.every_minutes} min. Start it with: sentinel watch")


@schedule_app.command("list")
def schedule_list(
    project: Annotated[str | None, typer.Option("--project", "-p")] = None,
) -> None:
    """List schedules, their next run and last result."""
    try:
        by_project = _services().schedules.list(project)
    except SentinelError as exc:
        raise _fail(exc) from exc
    table = look.table("Project", "Schedule", "Every", "Next run (UTC)", "Last", "State", "Task")
    for name, items in by_project.items():
        for s in items:
            state = "on" if s.enabled else ("paused after failures" if s.failures else "paused")
            table.add_row(
                name,
                s.id,
                f"{s.every_minutes} min",
                s.next_run.isoformat()[:16].replace("T", " "),
                s.last_status or "-",
                state,
                s.instruction[:50],
            )
    console.print(table)


def _toggle(project: str, sid: str, enabled: bool) -> None:
    try:
        s = _services().schedules.set_enabled(project, sid, enabled)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"{s.id}: {'on' if s.enabled else 'paused'}")


@schedule_app.command("pause")
def schedule_pause(schedule_id: str, project: ProjectOpt) -> None:
    """Stop a schedule from running."""
    _toggle(project, schedule_id, False)


@schedule_app.command("resume")
def schedule_resume(schedule_id: str, project: ProjectOpt) -> None:
    """Turn a schedule back on (also clears its failure count)."""
    _toggle(project, schedule_id, True)


@schedule_app.command("remove")
def schedule_remove(schedule_id: str, project: ProjectOpt) -> None:
    """Delete a schedule."""
    try:
        _services().schedules.remove(project, schedule_id)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Removed {schedule_id}.")


@app.command()
def watch(
    poll: Annotated[float, typer.Option(help="Seconds between checks for due tasks.")] = 30.0,
) -> None:
    """Run scheduled tasks unattended until Ctrl+C. Approval prompts are denied."""
    services = _services(unattended=True)
    stop = threading.Event()
    cancel = CancellationToken()
    console.print(
        f"[bold]Sentinel watch[/] started {datetime.now():%Y-%m-%d %H:%M}. "
        "Unattended: anything needing approval is denied. Ctrl+C to stop."
    )
    sink = ConsoleProgressSink(console)
    worker = threading.Thread(
        target=lambda: services.schedules.watch(sink, stop, poll_seconds=poll, cancel=cancel),
        daemon=True,
    )
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.5)
    except KeyboardInterrupt:
        console.print("[yellow]Stopping after the current step...[/]")
        cancel.cancel("watch stopped")
        stop.set()
        worker.join()


@app.command("demo-site")
def demo_site(port: int = 8765) -> None:
    """Serve the built-in practice site (with planted bugs) and create its project."""
    server = _services().demo.server(port)
    console.print(
        f"Demo site running at [bold]{server.url}[/] (project [bold]demo-site[/]).\n"
        "In another terminal, try:\n"
        '  sentinel run "Explore the demo site, try the search and the login, '
        'and record any bugs" -p demo-site\n'
        "Press Ctrl+C to stop."
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.stop()


def main() -> None:
    app()


# -- QA workflow -----------------------------------------------------------------


def _print_cases(cases: list[TestCase]) -> None:
    if not cases:
        console.print("No test cases yet. Write some with `sentinel qa design AREA`.")
        return
    table = look.table("Case", "Priority", "Status", "Area", "Title")
    for c in cases:
        table.add_row(c.id, c.priority.value, c.status.value, c.area[:24], c.title)
    console.print(table)


def _print_qa_run(result: QaRunResult) -> None:
    colours = {"passed": "green", "failed": "red", "blocked": "yellow", "error": "yellow"}
    for module, pages in result.by_module():
        console.print(look.module_line(console, module))
        for page in pages:
            table = look.table("Case", "Result", "Re-check", "Actual", title=page.place.page)
            for v in page.items:
                st = v.run.status.value
                table.add_row(
                    v.case.id,
                    f"[{colours[st]}]{st}[/]",
                    v.run.recheck.value or "-",
                    escape_markup(v.run.actual[:80]),
                )
            console.print(table)
    passed = sum(1 for v in result.runs if v.run.status.value == "passed")
    console.print(f"[bold]{passed} of {len(result.runs)} passed[/] (run {result.batch})")
    if result.report:
        console.print(f"Report: [link=file:///{result.report}]{result.report}[/link]")
    if result.excel:
        console.print(f"Excel:  {result.excel}")


@qa_app.command("design")
def qa_design(
    area: Annotated[str, typer.Argument(help="What to test, e.g. 'login and sign-up'.")],
    project: ProjectOpt,
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
    max_cases: Annotated[int, typer.Option(min=1, max=30)] = 8,
) -> None:
    """Stages 1-2: explore the area and write draft test cases for you to review."""
    services = _services(headless=False if headed else None)
    result = _background(
        lambda cancel: services.qa.design(
            project,
            area,
            approvals=ConsoleApprovalPort(console),
            sink=ConsoleProgressSink(console),
            grants=allow or [],
            cancel=cancel,
            max_cases=max_cases,
        )
    )
    _print_cases(result.cases)
    console.print(
        f"{len(result.cases)} draft case(s). "
        f"Review: [bold]sentinel cases show TC-01 -p {project}[/]"
        f"  Approve: [bold]sentinel cases approve all -p {project}[/]"
        f"  Run: [bold]sentinel qa run -p {project}[/]"
    )


@qa_app.command("runfile")
def qa_runfile(
    project: ProjectOpt,
    file: Annotated[str, typer.Argument(help="Imported file (default: the latest).")] = "",
    fixed: Annotated[
        bool, typer.Option(help="Apply the review's rewrites and new cases first.")
    ] = False,
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
) -> None:
    """Run your imported test cases in file order; results go into a copy of the file."""
    services = _services(headless=False if headed else None)
    if fixed:
        try:
            changed = services.qa.apply_review(project, file)
        except SentinelError as exc:
            raise _fail(exc) from exc
        console.print(f"Applied the review: {len(changed)} cases improved or added.")
    result = _background(
        lambda cancel: services.qa.run_file(
            project,
            file,
            approvals=ConsoleApprovalPort(console),
            sink=ConsoleProgressSink(console),
            grants=allow or [],
            cancel=cancel,
        )
    )
    _print_qa_run(result.run)
    console.print(f"Results in a copy of your file: {result.results}")


@cases_app.command("import")
def cases_import(
    file: Annotated[str, typer.Argument(help="Excel (.xlsx), CSV or Word (.docx) file.")],
    project: ProjectOpt,
) -> None:
    """Import test cases you already wrote, keeping their order (approved, ready to run)."""
    services = _services()
    try:
        sink = ConsoleProgressSink(console)
        got = services.qa.import_cases(project, file, sink=sink)
        review = services.qa.review_file(project, got.file, sink=sink)
    except SentinelError as exc:
        raise _fail(exc) from exc
    _print_cases(got.cases)
    console.print(f"Imported {len(got.cases)} cases in {len(got.scenarios)} scenarios.")
    if review.clean:
        console.print("Senior QA review: no weak spots found.")
    else:
        console.print(f"Senior QA review: {len(review.issues)} weak spots.")
        for line in review.lines():
            console.print(line, highlight=False)
    console.print(
        f"Run them in order: sentinel qa runfile -p {project}"
        + ("  (add --fixed to apply the suggested fixes first)" if review.fixes or
           review.additions else "")
    )  # fmt: skip


@qa_app.command("run")
def qa_run(
    project: ProjectOpt,
    case: Annotated[
        list[str] | None, typer.Option("--case", "-c", help="Only these cases.")
    ] = None,
    area: Annotated[str, typer.Option(help="Only approved cases in this area.")] = "",
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
    recheck: Annotated[bool, typer.Option(help="Replay failures without the model.")] = True,
    no_input: Annotated[bool, typer.Option(help="Deny every approval prompt.")] = False,
) -> None:
    """Stages 3-5: run approved cases, re-check failures, write the QA report and Excel."""
    services = _services(headless=False if headed else None)
    result = _background(
        lambda cancel: services.qa.run(
            project,
            approvals=ConsoleApprovalPort(console, assume_no=no_input),
            sink=ConsoleProgressSink(console),
            case_ids=case or [],
            area=area,
            grants=allow or [],
            cancel=cancel,
            recheck=recheck,
        )
    )
    _print_qa_run(result)


@suite_app.command("save")
def suite_save(
    name: Annotated[str, typer.Argument(help='Suite name, e.g. "Release 1.4".')],
    project: ProjectOpt,
) -> None:
    """Lock the approved test cases as a suite, in the app's order."""
    try:
        suite = _services().qa.save_suite(project, name)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Suite [bold]{suite.name}[/] locked: {len(suite.cases)} cases.")
    _print_suite(suite)


@suite_app.command("list")
def suite_list(project: ProjectOpt) -> None:
    """Every suite with its size and last result."""
    table = look.table("Suite", "Cases", "Modules", "Runs", "Last result")
    for v in _services().qa.suites(project):
        last = f"{v.last_passed}/{v.last_total} passed" if v.runs else "-"
        table.add_row(
            v.suite.name, str(len(v.suite.cases)), str(len(v.suite.modules())), str(v.runs), last
        )
    console.print(table)


@suite_app.command("show")
def suite_show(
    name: Annotated[str, typer.Argument(help="Suite name.")], project: ProjectOpt
) -> None:
    """The order a suite runs in."""
    try:
        suite, _ = _services().qa.suite(project, f'"{name}"')
    except SentinelError as exc:
        raise _fail(exc) from exc
    _print_suite(suite)


@suite_app.command("run")
def suite_run(
    name: Annotated[str, typer.Argument(help="Suite name.")],
    project: ProjectOpt,
    module: Annotated[
        list[str] | None, typer.Option("--module", "-m", help="Only these modules.")
    ] = None,
    case: Annotated[
        list[str] | None, typer.Option("--case", "-c", help="Only these cases.")
    ] = None,
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
    no_input: Annotated[bool, typer.Option(help="Deny every approval prompt.")] = False,
) -> None:
    """Run a suite in its saved order: all of it, some modules or some cases."""
    services = _services(headless=False if headed else None)
    scope = ", ".join([*(module or []), *(case or [])])
    try:
        result = _background(
            lambda cancel: services.qa.run_suite(
                project,
                f'"{name}" {scope}',
                approvals=ConsoleApprovalPort(console, assume_no=no_input),
                sink=ConsoleProgressSink(console),
                grants=allow or [],
                cancel=cancel,
            )
        )
    except SentinelError as exc:
        raise _fail(exc) from exc
    _print_qa_run(result.run)


@suite_app.command("export")
def suite_export(
    name: Annotated[str, typer.Argument(help="Suite name.")],
    project: ProjectOpt,
    fmt: Annotated[str, typer.Option("--format", "-f", help="excel or word")] = "excel",
) -> None:
    """The suite with its results as the QA workbook or document."""
    try:
        path = _services().qa.export_suite(project, f'"{name}" {fmt}')
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Saved: {path}")


@automation_app.command("connect")
def automation_connect(
    folder: Annotated[str, typer.Argument(help="The folder that holds pom.xml.")],
    project: ProjectOpt,
) -> None:
    """Remember where your framework is. Nothing in it is changed."""
    try:
        fw = _services().automation.connect(project, folder)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Connected {escape_markup(fw.root)}: {len(fw.suites)} suites.")


@automation_app.command("suites")
def automation_suites(project: ProjectOpt) -> None:
    """The suites of your framework."""
    try:
        fw = _services().automation.framework(project)
    except SentinelError as exc:
        raise _fail(exc) from exc
    table = look.table("Suite", "Title", "What it is")
    for s in fw.suites:
        table.add_row(
            s.name, escape_markup(s.title), "Android" if s.mobile else escape_markup(s.about)
        )
    console.print(table)


@automation_app.command("run")
def automation_run(
    suite: Annotated[str, typer.Argument(help="Suite name, e.g. smoke.")],
    project: ProjectOpt,
    role: Annotated[str, typer.Option("--as", help="Only this saved role login.")] = "",
    allow: AllowOpt = None,
    no_input: Annotated[bool, typer.Option(help="Deny every approval prompt.")] = False,
) -> None:
    """Run one suite with the saved logins. Exit code 1 when a test failed."""
    services = _services()
    done = _background(
        lambda cancel: services.automation.run(
            project,
            suite,
            role=role,
            approvals=ConsoleApprovalPort(console, assume_no=no_input),
            sink=ConsoleProgressSink(console),
            grants=allow or [],
            cancel=cancel,
        )
    )
    _print_automation(done)
    if done.run.problems:
        raise typer.Exit(code=1)


@automation_app.command("results")
def automation_results(project: ProjectOpt, suite: str = "") -> None:
    """How the last run went."""
    try:
        _print_automation(_services().automation.latest(project, suite))
    except SentinelError as exc:
        raise _fail(exc) from exc


def _print_automation(done: AutomationResult) -> None:
    console.print(f"[bold]{escape_markup(done.line)}[/] 0 tokens.")
    for r in done.run.problems:
        said = escape_markup(f"{r.title}: {r.reason}")
        console.print(f"  [red]{escape_markup(r.case_id or r.name)}[/] {said}")
    console.print(f"Report: [link=file:///{done.report}]{done.report}[/link]")


def _print_suite(suite: Suite) -> None:
    table = look.table("#", "Module", "Scenario", "Case", "Title")
    for i, c in enumerate(suite.cases, 1):
        table.add_row(str(i), c.area, c.scenario, c.id, c.title)
    console.print(table)


@qa_app.command("full")
def qa_full(
    area: Annotated[str, typer.Argument(help="What to test, e.g. 'login and sign-up'.")],
    project: ProjectOpt,
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
    auto: Annotated[bool, typer.Option(help="Approve the new cases without asking.")] = False,
) -> None:
    """All five stages: design, (you approve), run, re-check, report."""
    services = _services(headless=False if headed else None)
    design, run = _background(
        lambda cancel: services.qa.full(
            project,
            area,
            approvals=ConsoleApprovalPort(console),
            sink=ConsoleProgressSink(console),
            grants=allow or [],
            cancel=cancel,
            auto=auto,
        )
    )
    if run is None:
        _print_cases(design.cases)
        console.print("Stopped after design. Approve and run later with `sentinel qa run`.")
        return
    _print_qa_run(run)


@qa_app.command("report")
def qa_report(
    project: ProjectOpt,
    run: Annotated[str, typer.Argument(help="QA run ID (default: the latest).")] = "",
) -> None:
    """Rebuild a QA run's HTML report and Excel file."""
    try:
        html, excel = _services().qa.report(project, run)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"HTML:  {html}\nExcel: {excel}")


@qa_app.command("recheck")
def qa_recheck(finding_id: str, project: ProjectOpt, allow: AllowOpt = None) -> None:
    """Replay the run that found a finding, without the model, and compare."""
    services = _services()
    rep = _background(
        lambda _cancel: services.qa.recheck_finding(
            project,
            finding_id,
            approvals=ConsoleApprovalPort(console),
            sink=ConsoleProgressSink(console),
            grants=allow or [],
        )
    )
    colour = {"reproduced": "red", "not reproduced": "green"}.get(
        rep.result.verdict.value, "yellow"
    )
    console.print(
        f"[bold {colour}]{rep.result.verdict.value}[/]: {rep.result.reason}\n"
        f"{rep.finding.code} is now [bold]{rep.finding.status.value}[/] (replay {rep.replay_task})"
    )


@cases_app.command("list")
def cases_list(
    project: ProjectOpt,
    status: Annotated[CaseStatus | None, typer.Option(help="Only this status.")] = None,
    area: str = "",
) -> None:
    """List test cases."""
    try:
        _print_cases(_services().qa.cases(project, status, area))
    except SentinelError as exc:
        raise _fail(exc) from exc


@cases_app.command("show")
def cases_show(case_id: str, project: ProjectOpt) -> None:
    """Show one test case in full."""
    try:
        c = _services().qa.case(project, case_id)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(
        f"[bold]{c.id}[/] {c.title}  [dim]{c.priority.value} · {c.status.value} · {c.area}[/]"
    )
    if c.preconditions:
        console.print(f"Preconditions: {c.preconditions}")
    for i, step in enumerate(c.steps, 1):
        console.print(f"  {i}. {step}")
    console.print(f"Expected: {c.expected}")
    if c.data:
        console.print(f"Data: {c.data}")


def _set_cases(project: str, ids: list[str], status: CaseStatus) -> None:
    try:
        changed = _services().qa.set_status(project, ids, status)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"{len(changed)} case(s) {status.value}: " + ", ".join(c.id for c in changed))


@cases_app.command("approve")
def cases_approve(
    ids: Annotated[list[str], typer.Argument(help="Case IDs, or 'all' for every draft.")],
    project: ProjectOpt,
) -> None:
    """Approve draft cases so `sentinel qa run` runs them."""
    _set_cases(project, ids, CaseStatus.APPROVED)


@cases_app.command("retire")
def cases_retire(
    ids: Annotated[list[str], typer.Argument(help="Case IDs.")], project: ProjectOpt
) -> None:
    """Stop running these cases (they stay in history)."""
    _set_cases(project, ids, CaseStatus.RETIRED)


@cases_app.command("edit")
def cases_edit(
    case_id: str,
    project: ProjectOpt,
    title: str | None = None,
    priority: Annotated[str | None, typer.Option(help="high, medium or low.")] = None,
    expected: str | None = None,
    step: Annotated[list[str] | None, typer.Option(help="Replace all steps (repeat).")] = None,
    data: str | None = None,
) -> None:
    """Edit a case's title, priority, steps, expected result or data."""
    fields: dict[str, object] = {
        k: v
        for k, v in {
            "title": title, "priority": priority, "expected": expected, "steps": step, "data": data,
        }.items()
        if v
    }  # fmt: skip
    try:
        c = _services().qa.edit(project, case_id, **fields)
    except (SentinelError, ValueError) as exc:
        raise _fail(SentinelError(str(exc))) from exc
    console.print(f"Updated {c.id}: {c.title}")


@cases_app.command("export")
def cases_export(project: ProjectOpt) -> None:
    """Write all test cases to an Excel file."""
    try:
        console.print(f"Excel: {_services().qa.export_cases(project)}")
    except SentinelError as exc:
        raise _fail(exc) from exc


# -- chat --------------------------------------------------------------------------

GUIDE = (
    "Tell me what to do in your own words, or paste a site address.\n"
    "Tab takes the grey text. Nothing runs until you say yes."
)


class LineHelper(Completer, AutoSuggest):
    """What helps while typing (ADR-046): grey text for the rest of the line, a corrected
    line under it, the settings after a slash, and a few ideas on an empty line (down)."""

    def __init__(self) -> None:
        self.ahead = TypeAhead([], [])
        self._settings = command_hints()
        self._last = ("", "")
        self.copy = CopyKey('To close Sentinel, type "exit".')
        self.standing: Standing | None = None  # what the status bar shows; None = no bar

    def fixed(self, text: str) -> str:
        if self._last[0] != text:  # the screen asks several times for one key
            self._last = (text, self.ahead.fixed(text))
        return self._last[1]

    def get_suggestion(self, buffer: Buffer, document: Document) -> Suggestion | None:
        rest = "" if document.text_after_cursor else self.ahead.rest(document.text)
        return Suggestion(rest) if rest else None

    def get_completions(
        self, document: Document, complete_event: CompleteEvent
    ) -> Iterator[Completion]:
        text = document.text_before_cursor.lstrip()
        if not text:
            for line in self.ahead.starters:
                yield Completion(line)
        if not text.startswith("/") or " " in text:
            return
        for usage, what in self._settings:
            word, _, args = usage.partition(" ")
            if word.startswith(text.lower()):
                yield Completion(
                    word + (" " if args else ""),
                    start_position=-len(text),
                    display=usage,
                    display_meta=what,
                )

    def under(self) -> StyleAndTextTuples | None:
        """What is under the line being typed: the corrected line, then the status bar."""
        app = get_app()
        out: StyleAndTextTuples = []
        if better := self.fixed(app.current_buffer.text):
            out += [
                ("class:better", "      Did you mean: "),
                ("bold", better),
                ("class:quiet", "   Tab = use it"),
            ]
        if note := self.copy.note():
            out += [("", "\n" if better else ""), ("class:quiet", f"      {note}")]
        if self.standing is not None:
            left, right = look.standing_parts(self.standing)
            room = max(20, app.output.get_size().columns - 1)
            bar = look.bar_text(left, right, min(room, look.WIDEST))
            out += [("", "\n\n" if better or note else "\n"), ("class:bar", bar)]
        return out or None

    def keys(self) -> KeyBindings:
        keys = KeyBindings()
        self.copy.add_to(keys)

        @keys.add("tab")
        def _take(event: KeyPressEvent) -> None:  # pyright: ignore[reportUnusedFunction]
            buffer = event.current_buffer
            if buffer.complete_state:
                buffer.complete_next()
            elif better := self.fixed(buffer.text):
                buffer.document = Document(better, len(better))
            elif buffer.document.is_cursor_at_the_end and (
                rest := self.ahead.rest(buffer.text)
            ):  # asked anew: the drawn guess can be one key behind
                buffer.insert_text(rest)

        @keys.add("down", filter=Condition(_empty_line))
        def _ideas(event: KeyPressEvent) -> None:  # pyright: ignore[reportUnusedFunction]
            event.current_buffer.start_completion(select_first=False)

        return keys


def _empty_line() -> bool:
    buffer = get_app().current_buffer
    return not buffer.text and buffer.complete_state is None


def _typing_a_setting() -> bool:
    return get_app().current_buffer.text.lstrip().startswith("/")


class LineReader:
    """The typing line of a real terminal."""

    def __init__(self) -> None:
        self.help = LineHelper()
        self.session: PromptSession[str] = PromptSession(
            completer=self.help,
            complete_while_typing=Condition(_typing_a_setting),
            auto_suggest=self.help,
            bottom_toolbar=self.help.under,
            key_bindings=self.help.keys(),
            style=Style.from_dict(
                {
                    "auto-suggestion": look.QUIET,
                    "bottom-toolbar": "noreverse",
                    "better": look.WARN,
                    "quiet": look.QUIET,
                    "bar": f"{look.BAR} bg:{look.BAR_BACK}",
                    "completion-menu.completion": f"{look.BAR} bg:{look.BAR_BACK}",
                    "completion-menu.completion.current": f"#0c0c0c bg:{look.GOOD}",
                    "completion-menu.meta.completion": f"{look.QUIET} bg:{look.BAR_BACK}",
                    "completion-menu.meta.completion.current": f"#0c0c0c bg:{look.GOOD}",
                }
            ),
            reserve_space_for_menu=8,
            # the same colours as the rest; prompt-toolkit alone would round them to 256
            color_depth=ColorDepth.TRUE_COLOR if console.color_system == "truecolor" else None,
        )


def _read_line(prompt: str, reader: LineReader | None, ahead: TypeAhead | None = None) -> str:
    """One line from the person: with guesses in a real terminal, plain input otherwise
    (pipes, tests, terminals that cannot draw them)."""
    started = "".join(TYPED_AHEAD)  # typed while a run worked: carry it on (ADR-040)
    TYPED_AHEAD.clear()
    if reader is not None:
        reader.help.ahead = ahead or TypeAhead([], [])
        reader.help.copy.forget()
        return reader.session.prompt(
            [(f"bold {look.YOU}", f"{prompt} >"), ("", " ")], default=started
        )
    text = started + console.input(f"{speaker(prompt)} {escape_markup(started)}")
    better = ahead.fixed(text) if ahead is not None and sys.stdin.isatty() else ""
    if better:
        console.print(f"Did you mean: [bold]{escape_markup(better)}[/]")
        if console.input("[dim]Enter = yes, n = send it as typed:[/] ").strip().lower() != "n":
            return better
    return text


def _masked(text: str) -> str:
    text = hide_keys(text)
    hidden = mask_inline_login(text)
    return hidden if hidden != text else mask_typed_password(text)


def _hide_typed_password(text: str, prompt: str, reader: LineReader | None) -> None:
    """A login typed in one line: redraw that line with the password as *, and take it
    out of the up-arrow history, so it is not on screen or recalled later."""
    if sys.stdout.isatty():
        sys.stdout.write("\x1b[1A\x1b[2K")
        sys.stdout.flush()
        console.print(f"{speaker(prompt)} {escape_markup(_masked(text))}")
    if reader is not None:
        session = reader.session
        kept = InMemoryHistory()
        for line in session.history.get_strings():
            if line.strip() != text:
                kept.append_string(line)
        session.history = kept


def _line_reader() -> LineReader | None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        return LineReader()
    except Exception:  # an odd terminal: fall back to plain input
        return None


def _print_log(view: LogView) -> None:
    if not view.lines:
        console.print(f"Nothing logged yet. The log file will be {view.path}")
        return
    for line in view.lines:
        level = line[20:25].strip() if len(line) > 25 else ""
        style = {"ERROR": "red", "WARNI": "yellow", "DEBUG": "dim"}.get(level[:5], "")
        text = f"[{style}]{escape_markup(line)}[/]" if style else escape_markup(line)
        console.print(text, soft_wrap=True)  # one log line stays one line
    console.print(
        f"[dim]{view.path}  ·  debug lines {'on' if view.debug else 'off'}"
        '  ·  say "open the logs folder" to see the files[/]'
    )


def _open_folder(folder: str) -> None:
    Path(folder).mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(folder)  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.run(["open", folder], check=False)  # noqa: S603, S607
    else:
        subprocess.run(["xdg-open", folder], check=False)  # noqa: S603, S607


def _logs_command(services: Services, text: str) -> bool:
    """/logs, /logs open, /debug on|off: handled here. False for anything else."""
    words = text.lower().split()
    if words and words[0] == "/details":
        on = len(words) < 2 or words[1] in ("on", "yes", "1")
        _set_details(services.settings.switch("details", on))
        console.print(
            "Each step now also shows the technical view (tool, arguments, evidence IDs)."
            if on
            else "Back to plain words only. The technical view is still in the log and reports."
        )
        return True
    if not words or words[0] not in ("/logs", "/log", "/debug"):
        return False
    if words[0] == "/debug":
        on = len(words) < 2 or words[1] in ("on", "yes", "1")
        services.settings.switch("debug", on)
        console.print(f"Debug lines in the log are now {'on' if on else 'off'}.")
        return True
    view = services.logs.view()
    if len(words) > 1 and words[1] == "open":
        _open_folder(view.folder)
        console.print(f"Opened {view.folder}")
        return True
    _print_log(view)
    return True


def _said_before(history: Sequence[ChatMessage]) -> None:
    """The last things said, each on one line, so the chat is easy to pick up again."""
    for m in [m for m in history if not m.text.startswith("/")][-4:]:
        text = " ".join(m.text.split())
        if len(text) > 160:
            text = text[:160].rsplit(" ", 1)[0] + " ..."
        who = speaker("you" if m.role == "user" else "sentinel")
        console.print(f"{who} [dim]{escape_markup(text)}[/]")


def _print_models(services: Services) -> None:
    for line in _model_lines(services):
        console.print(f"  {line}", highlight=False)


def _model_lines(services: Services) -> list[str]:
    """Which model does what, in plain words."""
    routes, by_hand = services.providers.routes(), services.providers.by_hand()

    def show(role: str, unset: str) -> str:
        return (", then ".join(routes[role]) or unset) + (" (your choice)" * (role in by_hand))

    return [
        f"quick replies   {show('chat', 'same as demanding work')}",
        f"demanding work  {show('planner', 'same as the steps')}",
        f"doing steps     {show('actor', '[red]not set[/]')}",
        f"spare           {show('backup', 'the models above')}",
    ]


def _find_models(services: Services) -> bool:
    """Look up what the saved keys offer and pick a model for each kind of work."""
    with console.status("Finding the best models for your keys..."):
        return services.providers.prepare()


def _home_screen(services: Services) -> None:
    """The logo and two lines of help. Models, keys and the browser are in /settings; what
    is missing is asked for right after this."""
    if sys.stdin.isatty():
        _find_models(services)
    logo.show(console)
    console.print(f"\n[dim]{GUIDE}[/]")


def _test_models(services: Services) -> None:
    """A person at the keyboard: test new models while they type."""
    if sys.stdin.isatty():
        services.providers.test_in_background()


def _setup(services: Services) -> Services:
    """Ask for whatever is missing (key, models) right here. Returns fresh services so
    a new key is also known to the secret filter."""
    needs = services.chat.home().needs
    changed = False
    for need in needs:
        console.print(f"[yellow]Setup:[/] {need.message}")
        if need.kind == "key":
            provider = need.provider
            if provider == "nim" and not services.chat.home().routes.get("actor"):
                choice = _ask_line(
                    "  Which provider? 1) NVIDIA NIM  2) Groq  3) OpenRouter [1]", optional=True
                )
                provider = {"2": "groq", "3": "openrouter"}.get(choice.strip(), "nim")
            try:
                value = _ask_line(
                    f"  Paste your {provider} API key (shown as *)", secret=True, optional=True
                )
            except typer.Abort:  # Esc
                value = ""
            if not value.strip():
                console.print("  Skipped. Add it later with [bold]sentinel keys set[/].")
                continue
            try:
                services.chat.save_key(provider, value.strip())
            except SentinelError as exc:
                console.print(f"  [red]{exc}[/]")
                continue
            console.print("  Saved in the OS keyring.")
            changed = True
            services = _services()
        elif need.kind == "models":
            home = services.chat.home()
            if not home.keys:
                console.print("  Add a key first: [bold]sentinel keys set nim[/], then restart.")
                continue
            if _find_models(services):
                console.print("  I picked these models for you:")
                _print_models(services)
            elif not _choose_models(services, home.keys[0]):
                continue
            changed = True
    return _services() if changed else services


def _choose_models(services: Services, provider: str) -> bool:
    """Ask which of a provider's models to use. False when nothing was set."""
    hint = "nemotron" if provider == "nim" else ""
    label = f"  Search {provider} models (part of a name)" + (f" [{hint}]" if hint else "")
    search = _ask_line(label, optional=True).strip() or hint
    try:
        models = services.chat.find_models(provider, search)
    except SentinelError as exc:
        console.print(f"  [red]{exc}[/]  Set models later with `sentinel models use`.")
        return False
    if not models:
        console.print("  No models match. Set them later with `sentinel models use`.")
        return False
    for i, m in enumerate(models, 1):
        console.print(f"   {i:>2}) {m}")
    console.print("  Pick a model that supports tool calling (see its model card).")
    actor = models[_pick(len(models), "  Model for actions (number)") - 1]
    same = models.index(actor) + 1
    planner = models[_pick(len(models), "  Model for planning (number)", default=same) - 1]
    services.chat.set_models(provider, actor, planner)
    console.print(f"  Using {provider}:{actor} (actions) and {provider}:{planner} (planning).")
    return True


def _keys(services: Services, said: str) -> None:
    """/keys: show, add, change or remove an API key, typed hidden (ADR-046)."""
    words = said.lower().split()
    try:
        if words[:1] == ["remove"]:
            name = provider_name(" ".join(words[1:]))
            gone = services.chat.remove_key(name)
            console.print("Key removed." if gone else f"No saved key for {name}.")
            return
        if not words or words == ["add"]:
            console.print(services.chat.keys_text(), highlight=False)
            choice = _ask_line(
                "Which one? 1 NVIDIA, 2 Groq, 3 OpenRouter (Enter = none)", optional=True
            ).strip()
            name = {"1": "nim", "2": "groq", "3": "openrouter"}.get(choice, provider_name(choice))
            if not name:
                return
        else:
            name = provider_name(" ".join(w for w in words if w != "add"))
        get_provider(name)  # a wrong name is said before the key is asked for
        value = _ask_line(f"Paste the {name} API key (shown as *)", secret=True, optional=True)
        if not value.strip():
            console.print("Nothing changed.")
            return
        services.chat.save_key(name, value)
    except (typer.Abort, EOFError, KeyboardInterrupt):
        console.print("\nNothing changed.")
        return
    except SentinelError as exc:
        console.print(f"[red]{exc}[/]")
        return
    console.print("[green]Key saved[/] in the OS keyring.")
    try:
        count = len(services.providers.list_models(name))
    except SentinelError as exc:
        console.print(f"[yellow]But {name} did not accept it or could not be reached:[/] {exc}")
        return
    console.print(f"{name} answered: {count} models to choose from.")
    if _find_models(services):
        console.print("I pick the models myself, now also from this key:")
        _print_models(services)
        _test_models(services)
    elif not services.chat.home().routes.get("actor"):
        _choose_models(services, name)


def _pick(count: int, question: str, default: int = 1) -> int:
    while True:
        raw = _ask_line(f"{question} [{default}]", optional=True).strip() or str(default)
        if raw.strip().isdigit() and 1 <= int(raw) <= count:
            return int(raw)
        console.print(f"  Type a number from 1 to {count}.")


def _already_shown(reply: ChatReply) -> bool:
    """The answer was written on screen as it came (ADR-040). If another model's answer
    was used in the end, it differs, and is shown in full."""
    if not reply.streamed:
        return False
    seen, final = " ".join(reply.streamed.split()), " ".join(reply.text.split())
    return SequenceMatcher(None, seen, final).quick_ratio() >= 0.9


def _say(text: str, *, kind: str = "command") -> None:
    """Sentinel's words after its name; an answer is laid out by the writer."""
    name = "[bold red]sentinel >[/]" if kind == "error" else speaker("sentinel")
    if kind == "answer":
        console.print(name, end=" ")
        writer = AnswerWriter(console, len("sentinel > "))
        writer.feed(text.strip())
        writer.end()
        return
    console.print(name, end=" ")
    console.print(text, markup=False, highlight=False)


def _show_view(reply: ChatReply, view: View, around: tuple[str, str]) -> None:
    """A box or a table in place of the part of the text it stands for (ADR-050)."""
    before, after = around
    if before:
        _say(before)
    if view.title:
        console.print(look.view_box(console, view), soft_wrap=True)
    if view.lead:
        _say(view.lead)
    if view.rows:
        console.print(look.view_table(console, view), highlight=False)
    if view.parts:
        for made in look.view_parts(console, view):
            console.print(made, highlight=False)
    if view.after:
        console.print(f"[dim]{escape_markup(view.after)}[/]")
    if after:  # mostly the model's "Next: ..."
        _say(after, kind="answer")


def _show_reply(reply: ChatReply) -> list[ChatOption]:
    console.print()
    view = reply.view
    around = view.around(reply.text) if view is not None else None
    if _already_shown(reply):
        pass  # it was written on screen as it came; the line is ended above
    elif view is not None and around is not None:
        _show_view(reply, view, around)
        if view.first_only:
            return reply.options
    else:
        _say(reply.text, kind=reply.kind)
    if reply.options:
        console.print()
    _show_picks([look.Pick(o.label, o.about, o.size, o.recommended) for o in reply.options])
    return reply.options


def _show_picks(picks: Sequence[look.Pick]) -> None:
    for line in look.pick_lines(console, picks):
        console.print(line, highlight=False)


_PICKS = re.compile(r"^\d+(?:\s*(?:,|;|&|\+|then|and|\s)\s*\d+)*$", re.IGNORECASE)


def _picks(text: str, count: int) -> list[int]:
    """Option numbers typed as "2", "2 then 1", "1, 3" or "2 and 1", in order. Empty
    when the text is something else or a number is not on the list."""
    if not _PICKS.match(text.strip()):
        return []
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    return numbers if all(1 <= n <= count for n in numbers) else []


def _ask_line(label: str, *, secret: bool = False, optional: bool = False) -> str:
    """One answer typed here. A password shows a * for each character typed, so you can
    see it is being taken, but never the characters themselves. ``optional``: Enter
    alone is an answer. Esc leaves the question (``typer.Abort``)."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            return typed(f"{label}: ", secret=secret)
        except EOFError:
            raise typer.Abort from None
    if optional:
        return str(typer.prompt(label, default="", show_default=False, hide_input=secret))
    return typer.prompt(label, hide_input=secret)


def _login(services: Services, project: str, *, forget: bool, role: str = "") -> bool:
    """Ask for a test login here, so the password never goes through the chat.
    ``/login Tenant`` saves the login for that role (ADR-033). True when a login was saved."""
    if not project:
        console.print('Paste the site\'s URL first, then say "save a login".')
        return False
    if forget:
        done = services.chat.forget_login(project, role)
        console.print("Saved login removed." if done else "No saved login for this site.")
        return False
    who = f" as {role}" if role else ""
    console.print(
        f"[dim]Test account for {project}{who}. It is kept in your OS keyring and only "
        "typed into the site's login form. For another role, say \"save a login for "
        'Tenant".[/]'
    )
    old = services.chat.unnamed_login(project) if role else ""
    if old and not any(r.lower() == role.lower() for r in services.chat.roles(project)):
        try:
            keep = _ask_line(
                f"Use the login already saved ({old}) as {role}? [Y/n]", optional=True
            ).strip()
            if keep.lower() in ("", "y", "yes"):
                pick = _ask_line(
                    f"Role to choose in the site's login list (Enter for '{role}')", optional=True
                ).strip()
                services.chat.name_login(project, role, pick)
                console.print(
                    f"[green]Kept as the {role} login.[/] No password typed again. "
                    f"{services.chat.login_line(project)}"
                )
                return True
        except (typer.Abort, EOFError, KeyboardInterrupt):
            console.print("\nNot saved.")
            return False
    try:
        username = _ask_line("User name (email or mobile number)").strip()
        password = _ask_line("Password (shown as *)", secret=True)
        pick = ""
        if role:
            pick = _ask_line(
                f"Role to choose in the site's login list (Enter for '{role}')", optional=True
            ).strip()
        services.chat.save_login(project, username, password, role, pick)
    except (typer.Abort, EOFError, KeyboardInterrupt):
        console.print("\nNot saved.")
        return False
    except SentinelError as exc:
        console.print(f"[red]{exc}[/]")
        return False
    console.print(f"[green]Login saved.[/] {services.chat.login_line(project)}")
    console.print(f"[dim]Password: {'*' * len(password)} ({len(password)} characters)[/]")
    console.print("Ask me to log in and test, e.g. 'log in and explore'.")
    return True


def _settings_mode(services: Services, session: ChatSession, typing: LineReader | None) -> bool:
    """Settings mode (ADR-047): the chat stops, every setting is shown and changed here.
    True when something changed, so Sentinel has to restart."""
    before = services.settings.stamp(session.project)
    _show_settings(services, session.project)
    if typing is not None:
        typing.help.standing = None
    while True:
        try:
            console.print()
            text = _read_line("settings", typing, SETTINGS_AHEAD).strip()
            if _masked(text) != text:
                _hide_typed_password(text, "settings", typing)
        except (EOFError, KeyboardInterrupt):
            break
        login = parse_inline_login(text)
        if typed_keys(text) or (login is not None and session.project):
            reply = services.chat.turn(  # saved and hidden the way the chat does it
                session,
                text,
                approvals=ConsoleApprovalPort(console),
                sink=ConsoleProgressSink(console),
            )
            console.print(reply.text, markup=False, highlight=False)
            continue
        command = services.settings.command(session.project, text)
        if command == "/done":
            break
        if not command:
            console.print("That is work for the chat. Pick a setting, or say [bold]done[/].")
            continue
        try:
            if command != "/settings":
                _change_setting(services, session.project, command)
        except (typer.Abort, EOFError, KeyboardInterrupt):
            console.print("\nNothing changed.")
        except SentinelError as exc:
            console.print(f"[red]{exc}[/]")
        _show_settings(services, session.project)
    return services.settings.stamp(session.project) != before


SETTINGS_AHEAD = TypeAhead(
    [
        "add an API key", "add a Groq key", "change the models", "save a login for",
        "show me the browser", "hide the browser", "turn on technical details",
        "turn off technical details", "turn on detailed logging", "turn off detailed logging",
        "done",
    ],
    [],
    starters=["API keys", "models", "logins", "browser", "done"],
)  # fmt: skip


def _show_settings(services: Services, project: str) -> None:
    rows = services.settings.lines(project)
    width = max(len(r.label) for r in rows)
    body = "\n".join(
        f"[bold cyan]{n})[/] {r.label:<{width}}  {escape_markup(r.value)}"
        for n, r in enumerate(rows, 1)
    )
    console.print(
        look.panel(
            console,
            f"{body}\n[bold cyan]0)[/] Done: restart Sentinel and go back to the chat",
            "Settings mode",
        )
    )
    console.print('[dim]Type a number or say it, for example "add a Groq key".[/]')


def _change_setting(services: Services, project: str, command: str) -> None:
    verb, _, rest = command[1:].partition(" ")
    verb, rest = verb.lower(), rest.strip()
    if verb == "keys":
        _keys(services, rest or "add")
    elif verb == "models":
        _change_model(services)
    elif verb in ("login", "logout"):
        if project := project or _pick_project(services):
            if verb == "logout" or rest:
                _login(services, project, forget=verb == "logout", role=rest)
            else:
                _add_logins(services, project)
    else:
        name: Switch = "browser" if verb == "browser" else "debug"
        if verb == "details":
            name = "details"
        on = services.settings.switch(name, _on_or_off(rest))
        if name == "details":
            _set_details(on)


def _on_or_off(word: str) -> bool | None:
    if not word:
        return None
    return word.lower() in ("on", "yes", "1", "show", "live", "visible")


def _set_details(on: bool) -> None:
    if on:
        DETAILS.set()
    else:
        DETAILS.clear()


def _pick_project(services: Services) -> str:
    projects = services.chat.projects()
    if not projects:
        console.print("No site is saved yet. Paste its URL in the chat first.")
        return ""
    console.print("Which site?")
    _show_picks([look.Pick(p.name, p.url) for p in projects])
    return projects[_pick(len(projects), "Site (number)") - 1].name


def _add_logins(services: Services, project: str) -> None:
    """One login after another, each for its own role."""
    users = services.chat.saved_users(project)
    if users:
        shown = ", ".join(f"{role or 'no role'}: {user}" for role, user in users)
        console.print(f"Saved for {project}: {escape_markup(shown)}", highlight=False)
    ask = "Role for the login, e.g. Super Admin or Tenant (Enter = done)"
    while said := _ask_line(ask, optional=True).strip():
        _login(services, project, forget=False, role=services.chat.role_name(project, said))
        ask = "Another role (Enter = done)"


MODEL_JOBS = [
    ("actor", "doing the steps"),
    ("planner", "demanding work: plans, documents, hard questions"),
    ("chat", "quick replies"),
    ("backup", "spare, when the others do not answer"),
]


def _change_model(services: Services) -> None:
    """Choose the model for one job by hand, or let Sentinel pick them all (ADR-054)."""
    keys = services.chat.home().keys
    if not keys:
        console.print("Add an API key first (1).")
        return
    console.print("Which model do you want to change?")
    _show_picks([*(look.Pick(what) for _, what in MODEL_JOBS), look.Pick("pick them all for me")])
    job = _pick(len(MODEL_JOBS) + 1, "Job (number)", default=len(MODEL_JOBS) + 1)
    if job > len(MODEL_JOBS):
        services.providers.pick_for_me()
        services.providers.prepare()
        console.print("[green]Done.[/] I pick the models myself.")
        _print_models(services)
        return
    role, what = MODEL_JOBS[job - 1]
    provider = keys[0]
    if len(keys) > 1:
        console.print("From which provider?")
        _show_picks([look.Pick(name) for name in keys])
        provider = keys[_pick(len(keys), "Provider (number)") - 1]
    search = _ask_line(f"Part of the {provider} model's name (Enter = all)", optional=True)
    models = services.chat.find_models(provider, search.strip())
    if not models:
        console.print("No models match. Nothing changed.")
        return
    _show_picks([look.Pick(m) for m in models])
    model = models[_pick(len(models), "Model (number)") - 1]
    services.settings.use_model(role, provider, model)
    console.print(f"[green]Changed.[/] For {what}: {provider}:{model}", highlight=False)


def _restarted(services: Services) -> Services:
    """Start again after settings mode, in the same window: everything is built anew from
    the saved settings and keys, as at a normal start (ADR-047)."""
    console.print("\n[bold green]Restarting Sentinel with your new settings...[/]\n")
    demo = services.chat.stop_demo()
    services = _services()
    _start_log(services, "restart after settings")
    _home_screen(services)
    services = _setup(services)
    _test_models(services)
    if demo:
        services.chat.start_demo()
    return services


def _start_log(services: Services, command: str, *, debug: bool = False) -> None:
    """The log file and the saved screen settings, at every start."""
    services.logs.start(debug=debug or services.settings.is_on("debug"), command=command)
    _set_details(services.settings.is_on("details"))


@_ctrl_c_copies()
def _chat_loop(
    project: str, *, resume: bool, allow: list[Permission], headed: bool, start: bool
) -> None:
    services = _services(headless=False if headed else None)
    if start:
        _home_screen(services)
        services = _setup(services)
        if headed:
            services = _services(headless=False)
        _test_models(services)
    try:
        session = services.chat.reopen(project)  # closing the window ends nothing (ADR-061)
        if start and not session.project:  # no last site, but a run that was cut off
            cut_off = next((u.project for u in services.resume.unfinished()), "")
            session = services.chat.reopen(cut_off) if cut_off else session
    except SentinelError as exc:
        raise _fail(exc) from exc
    if not start:
        console.print(f"[dim]{GUIDE}[/]")
    _said_before(session.history)
    approvals = ConsoleApprovalPort(console)
    sink = ConsoleProgressSink(console)
    options = _show_reply(services.chat.welcome(session))
    typing = _line_reader()
    waiting: list[str] = []  # typed during a run, too late for it: the next messages
    try:
        while True:
            who = ", ".join(x for x in (session.project, session.acting) if x)
            prompt = f"you ({who})" if who and typing is None else "you"  # else: the bar has it
            try:
                console.print()
                if typing is not None:
                    typing.help.standing = services.chat.standing(session)
                if waiting:
                    text = waiting.pop(0)
                    console.print(f"{speaker(prompt)} {escape_markup(text)}")
                else:
                    text = _read_line(prompt, typing, services.chat.type_ahead(session)).strip()
                if _masked(text) != text:
                    _hide_typed_password(text, prompt, typing)
            except (EOFError, KeyboardInterrupt):
                console.print("\nBye.")
                return
            if not text:
                continue
            picks, said = _picks(text, len(options)), ""
            if not picks and (both := split_pick(text, len(options))):  # "1, as Tenant"
                picks, said = both
            if said:
                turns = services.chat.plan_pick([options[n - 1] for n in picks], said)
            elif picks:
                turns = [Turn(text=options[n - 1].command) for n in picks]
            else:  # plain words (ADR-037)
                turns = [Turn(text=services.chat.meant(session, text) or text)]
            for n in picks:
                console.print(f"[dim]-> {options[n - 1].label}[/]")
            if any(t.picked for t in turns):
                console.print(f"[dim]   with: {escape_markup(_masked(said))}[/]")
            for turn in turns:
                command, picked = turn.text, turn.picked
                verb, _, role = command.partition(" ")
                if verb.lower() in ("/login", "/logout") and parse_inline_login(command) is None:
                    _login(
                        services,
                        session.project,
                        forget=verb.lower() == "/logout",
                        role=role.strip().strip("\"'"),
                    )
                    continue
                if verb.lower() == "/settings":
                    if _settings_mode(services, session, typing):
                        services = _restarted(services)
                        if session.project:
                            console.print(f"You are back in the chat about {session.project}.")
                        options = _show_reply(services.chat.welcome(session))
                    else:
                        console.print("Nothing changed. Back to the chat.")
                    break
                if verb.lower() == "/keys" and not typed_keys(command):
                    _keys(services, role)
                    continue
                if _logs_command(services, command):
                    continue
                token = CancellationToken()
                try:
                    reply = _background(
                        lambda cancel, text=command, picked=picked, chat=services.chat: chat.turn(
                            session, text, approvals=approvals, sink=sink, grants=allow,
                            cancel=cancel, picked=picked,
                        ),
                        cancel=token,
                        overhear=lambda said, token=token, chat=services.chat: chat.overhear(
                            session, said, token
                        ),
                    )  # fmt: skip
                except typer.Exit:  # the error is printed; the chat goes on
                    console.print(
                        "[yellow]That stopped early. You are still in the chat"
                        + (
                            ': say "continue" to go on with it, or tell me what to do '
                            "differently.[/]"
                            if session.work is not None
                            else ".[/]"
                        )
                    )
                    waiting += [token.instead] if token.instead else token.unheard()
                    break
                waiting += [token.instead] if token.instead else token.unheard()
                if reply.kind == "exit":
                    console.print(reply.text)
                    return
                cut_off = sink.speaking and not _already_shown(reply)
                sink.stop_speaking()
                if cut_off:
                    console.print("[dim](another model answered; its answer:)[/]")
                options = _show_reply(reply)
                if reply.login is not None:  # asked in plain words: ask it here, hidden
                    ask = reply.login
                    saved = _login(services, session.project, forget=ask.forget, role=ask.role)
                    if saved and ask.then:  # go on with what was asked for
                        turns.append(Turn(text=ask.then))
                if said and not reply.went_on:  # the first step did not happen
                    break
    finally:
        services.chat.stop_demo()


@app.callback(invoke_without_command=True)
def start(
    ctx: typer.Context,
    project: Annotated[str, typer.Option("--project", "-p", help="Open this project.")] = "",
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
    no_update: Annotated[
        bool, typer.Option("--no-update", help="Skip the update check (launcher only).")
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", help="Also write DEBUG lines to sentinel.log.")
    ] = False,
) -> None:
    """Sentinel: a local, terminal-first QA agent. Run with no command to start the chat."""
    _start_log(_services(), ctx.invoked_subcommand or "chat", debug=debug)
    if ctx.invoked_subcommand is None:
        _chat_loop(project, resume=False, allow=allow or [], headed=headed, start=True)


@app.command("auto")
def auto_run(
    project: ProjectOpt,
    features: Annotated[str, typer.Argument(help="What to test, e.g. 'login, PIM, leave'.")] = "",
    resume: Annotated[bool, typer.Option(help="Continue the last stopped job.")] = False,
    every: Annotated[
        int, typer.Option(min=0, help="Then rerun the cases every N minutes until stopped.")
    ] = 0,
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
) -> None:
    """Hands-off QA: learn, design, run, re-check and save each feature. Esc stops it."""
    services = _services(headless=False if headed else None)
    sink = ConsoleProgressSink(console)
    if resume:
        job = _background(
            lambda cancel: services.auto.resume(
                project, sink=sink, cancel=cancel, grants=allow or []
            )
        )
    else:
        job = _background(
            lambda cancel: services.auto.start(
                project, features, sink=sink, cancel=cancel, grants=allow or [],
                every_minutes=every,
            )
        )  # fmt: skip
    console.print(auto_summary(job))
    if job.status.value != "done":
        console.print(f"Continue with: sentinel auto --resume -p {project}")


@app.command()
def chat(
    project: Annotated[str, typer.Option("--project", "-p", help="Project name.")] = "",
    resume: Annotated[bool, typer.Option(help="Continue the last chat.")] = False,
    allow: AllowOpt = None,
    headed: HeadedOpt = False,
) -> None:
    """Chat with Sentinel. Ask questions, paste a site URL, or ask it to test something."""
    _chat_loop(project, resume=resume, allow=allow or [], headed=headed, start=False)
