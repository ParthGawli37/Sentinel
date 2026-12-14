"""Sentinel CLI. Commands only parse arguments, call one service and render (ADR-001)."""

from __future__ import annotations

import threading
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from sentinel import __version__
from sentinel.core.errors import SentinelError
from sentinel.interfaces.cli.ports import ConsoleApprovalPort, ConsoleProgressSink
from sentinel.policy import EnvClass, Permission
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services import CheckStatus, DoctorService, Services, TaskResult, build_services

app = typer.Typer(
    name="sentinel",
    help="Sentinel: a local, terminal-first QA agent.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
project_app = typer.Typer(help="Create and inspect projects (one per app under test).")
models_app = typer.Typer(help="Find models and choose which ones Sentinel uses.")
app.add_typer(project_app, name="project")
app.add_typer(models_app, name="models")
console = Console()

_STYLE = {CheckStatus.OK: "green", CheckStatus.WARN: "yellow", CheckStatus.MISSING: "red"}
ProjectOpt = Annotated[str, typer.Option("--project", "-p", help="Project name.")]


def _services() -> Services:
    return build_services()


def _fail(exc: SentinelError) -> typer.Exit:
    console.print(f"[red]Error:[/] {exc}")
    return typer.Exit(code=2)


@app.command()
def version() -> None:
    """Show the Sentinel version."""
    console.print(f"sentinel {__version__}")


@app.command()
def doctor() -> None:
    """Check this machine for everything Sentinel's capabilities need."""
    report = DoctorService().check()
    table = Table(title=f"Sentinel doctor ({report.platform})")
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
) -> None:
    """Add or replace a target URL on a project."""
    try:
        _services().projects.add_target(project, name=name, url=url, env=env)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"Target [bold]{name}[/] -> {url} ({env.value})")


@project_app.command("list")
def project_list() -> None:
    """List projects and their targets."""
    table = Table("Project", "Targets")
    for p in _services().projects.list():
        targets = "\n".join(f"{t.name}: {t.url} ({t.env.value})" for t in p.targets)
        table.add_row(p.name, targets or "-")
    console.print(table)


@app.command()
def providers() -> None:
    """Show model providers and whether their API key is set."""
    table = Table("Provider", "Key", "Endpoint")
    for p in _services().providers.status():
        key = "[green]set[/]" if p.configured else f"[red]missing[/] ({p.key_env})"
        table.add_row(p.label, key if p.key_env else "[dim]not needed[/]", p.base_url)
    console.print(table)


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
    role: Annotated[str, typer.Argument(help="planner or actor.")],
    routes: Annotated[list[str], typer.Argument(help="provider:model, in fallback order.")],
) -> None:
    """Set the model chain for a role, e.g. `models use actor nim:<id> groq:<id>`."""
    try:
        saved = _services().providers.set_routes(role, routes)
    except SentinelError as exc:
        raise _fail(exc) from exc
    console.print(f"{role}: " + " -> ".join(saved))


@models_app.command("show")
def models_show() -> None:
    """Show the configured model chains."""
    for role, chain in _services().providers.routes().items():
        console.print(f"{role}: " + (" -> ".join(chain) or "[dim](not set)[/]"))


@app.command()
def run(
    instruction: str,
    project: ProjectOpt,
    allow: Annotated[
        list[Permission] | None,
        typer.Option(help="Grant a permission for this task (repeatable)."),
    ] = None,
    no_input: Annotated[bool, typer.Option(help="Deny every approval prompt.")] = False,
    max_steps: Annotated[int, typer.Option(min=1, max=200)] = 20,
) -> None:
    """Run a QA task: plan, act through tools, collect evidence, report."""
    services = _services()
    cancel = CancellationToken()
    outcome: list[TaskResult | SentinelError] = []

    def work() -> None:
        try:
            outcome.append(
                services.tasks.run(
                    project,
                    instruction,
                    approvals=ConsoleApprovalPort(console, assume_no=no_input),
                    sink=ConsoleProgressSink(console),
                    cancel=cancel,
                    grants=allow or [],
                    max_steps=max_steps,
                )
            )
        except SentinelError as exc:
            outcome.append(exc)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.2)
    except KeyboardInterrupt:
        console.print("[yellow]Cancelling after the current step... (Ctrl+C again to quit)[/]")
        cancel.cancel()
        worker.join()
    result = outcome[0] if outcome else None
    if isinstance(result, SentinelError):
        raise _fail(result)
    if result is None:
        raise typer.Exit(code=2)
    colour = {"done": "green", "cancelled": "yellow"}.get(result.status.value, "red")
    verdict = "" if result.passed is None else (" PASSED" if result.passed else " FOUND ISSUES")
    console.print(
        f"\n[bold {colour}]{result.status.value.upper()}{verdict}[/] "
        f"({result.steps} steps, task {result.task_id})\n{result.summary}"
    )
    if result.status.value != "done":
        raise typer.Exit(code=1)


@app.command()
def status(project: ProjectOpt, limit: int = 20) -> None:
    """List recent tasks for a project."""
    try:
        tasks = _services().tasks.list(project, limit)
    except SentinelError as exc:
        raise _fail(exc) from exc
    table = Table("Task", "Status", "Updated", "Instruction")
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
    steps = Table("#", "Tool", "Decision", "OK", "Evidence")
    for s in d.steps:
        steps.add_row(
            str(s.seq), s.tool, s.decision, "yes" if s.ok else "no", ", ".join(s.evidence_ids)
        )
    console.print(steps)
    ev = Table("Evidence", "Kind", "Type", "Bytes", "SHA-256")
    for e in d.evidence:
        ev.add_row(e.id, e.kind, e.media_type, str(e.size), e.sha256[:16])
    console.print(ev)
    console.print(f"\n[bold]Summary[/]\n{d.task.summary or '-'}")


@app.command()
def logs(task_id: str, project: ProjectOpt) -> None:
    """Print a task's execution log."""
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


def main() -> None:
    app()
