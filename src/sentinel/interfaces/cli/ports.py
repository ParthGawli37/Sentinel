"""CLI implementations of the ports: Rich output and terminal prompts."""

from __future__ import annotations

import threading
from urllib.parse import urlparse

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressEvent

# Set while a question is on screen, so the Esc watcher (app.py) leaves the keys alone.
ASKING = threading.Event()


class ConsoleApprovalPort:
    """Asks in the terminal: y (yes, once), n (no) or a (yes to every request like this
    one, same kind of action on the same site, until the program ends)."""

    def __init__(self, console: Console, assume_no: bool = False) -> None:
        self._console = console
        self._assume_no = assume_no
        self._lock = threading.Lock()
        self._always: set[tuple[str, str]] = set()

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        key = (request.permission, urlparse(request.target).hostname or request.target)
        with self._lock:
            if key in self._always:
                return ApprovalDecision.ALLOW
            self._console.print(
                f"[bold yellow]Approval needed:[/] {request.action} -> {request.target}\n"
                f"  needs [bold]{request.permission}[/] ({request.reason})"
            )
            if self._assume_no:
                self._console.print("  [red]denied[/] (non-interactive)")
                return ApprovalDecision.DENY
            ASKING.set()
            try:
                answer = Prompt.ask(
                    "  Allow? [bold]y[/]es once, [bold]n[/]o, [bold]a[/]ll like this",
                    choices=["y", "n", "a"],
                    default="n",
                    show_choices=False,
                    console=self._console,
                )
            finally:
                ASKING.clear()
            if answer == "a":
                self._always.add(key)
            return ApprovalDecision.ALLOW if answer in ("y", "a") else ApprovalDecision.DENY


class ConsoleProgressSink:
    def __init__(self, console: Console) -> None:
        self._console = console

    def publish(self, event: ProgressEvent) -> None:
        c = self._console
        match event.kind:
            case "task.planning":
                c.print("[dim]Planning...[/]")
            case "task.plan":
                c.print(Panel(event.message or "(no plan)", title="Plan", expand=False))
            case "step.started":
                c.print(f"[cyan]>[/] {event.message} {event.data.get('arguments', '')}")
            case "step.finished":
                if event.data.get("ok"):
                    mark = "[green]ok[/]"
                elif event.message.startswith(("Done:", "Now on page")):
                    mark = "[yellow]page issue[/]"  # the action worked; the page showed errors
                else:
                    mark = "[red]failed[/]"
                ev = ", ".join(str(e) for e in event.data.get("evidence", []))  # type: ignore[union-attr]
                c.print(f"  {mark} {event.message}  [dim]{ev}[/]")
            case "provider.fallback":
                pass  # switching models is quiet (ADR-021); the answer line names the model
            case "provider.backup":
                c.print(f"[dim]· model: {event.message}[/]")
            case "task.finished":
                pass
            case "watch.run":
                c.print(f"\n[bold cyan]{event.at:%H:%M}[/] scheduled run: {event.message}")
            case "watch.done":
                paused = " [red](schedule paused after repeated failures)[/]"
                c.print(
                    f"[bold]{event.at:%H:%M}[/] {event.message}"
                    + (paused if event.data.get("paused") else "")
                )
                if event.data.get("report"):
                    c.print(f"  report: {event.data['report']}")
            case "qa.designed":
                c.print(Panel(event.message, title="New test cases", expand=False))
            case "qa.suite":
                c.print(f"\n[bold green]Suite[/] {event.message}")
            case "qa.case":
                c.print(f"\n[bold cyan]Test case[/] {event.message}")
            case "qa.recheck":
                c.print(f"[magenta]Re-check[/] {event.message} (no model, same actions)")
            case "qa.result":
                colour = {"passed": "green", "failed": "red"}.get(
                    str(event.data.get("status", "")), "yellow"
                )
                c.print(f"[bold {colour}]Result[/] {event.message}")
            case "explore.map":
                c.print(f"\n[bold green]Explore[/] {event.message} (whole menu, in order)")
            case "explore.item":
                c.print(f"\n[bold green]Explore[/] {event.message}")
            case "auto.stage":
                c.print(f"\n[bold green]{event.at:%H:%M} Auto[/] {event.message}")
            case "auto.blocked":
                c.print(f"[bold red]Blocked[/] {event.message} (moving on)")
            case "auto.round":
                c.print(f"\n[bold cyan]{event.at:%H:%M} Repeat run[/] {event.message}")
            case "auto.finished" | "auto.stopped":
                c.print(f"[bold]Autonomous run {event.message}[/]")
            case _:
                c.print(f"[dim]{event.kind}: {event.message}[/]")
