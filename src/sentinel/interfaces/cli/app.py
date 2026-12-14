"""Sentinel CLI entry point. Commands only parse arguments, call one service and render."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from sentinel import __version__
from sentinel.services import CheckStatus, DoctorService

app = typer.Typer(
    name="sentinel",
    help="Sentinel: a local, terminal-first QA agent.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

_STYLE = {CheckStatus.OK: "green", CheckStatus.WARN: "yellow", CheckStatus.MISSING: "red"}


@app.command()
def version() -> None:
    """Show the Sentinel version."""
    console.print(f"sentinel {__version__}")


@app.command()
def doctor() -> None:
    """Check this machine for everything Sentinel's capabilities need."""
    report = DoctorService().check()
    table = Table(title=f"Sentinel doctor ({report.platform})")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    table.add_column("Needed for")
    for c in report.checks:
        style = _STYLE[c.status]
        table.add_row(c.name, f"[{style}]{c.status.value}[/{style}]", c.detail, c.needed_for)
    console.print(table)
    if not report.healthy:
        raise typer.Exit(code=1)


def main() -> None:
    app()
