"""CLI implementations of the ports: Rich output and terminal prompts."""

from __future__ import annotations

import threading

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm

from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressEvent


class ConsoleApprovalPort:
    def __init__(self, console: Console, assume_no: bool = False) -> None:
        self._console = console
        self._assume_no = assume_no
        self._lock = threading.Lock()

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        with self._lock:
            self._console.print(
                f"[bold yellow]Approval needed:[/] {request.action} -> {request.target}\n"
                f"  needs [bold]{request.permission}[/] ({request.reason})"
            )
            if self._assume_no:
                self._console.print("  [red]denied[/] (non-interactive)")
                return ApprovalDecision.DENY
            ok = Confirm.ask("  Allow this once?", default=False, console=self._console)
            return ApprovalDecision.ALLOW if ok else ApprovalDecision.DENY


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
                mark = "[green]ok[/]" if event.data.get("ok") else "[red]failed[/]"
                ev = ", ".join(str(e) for e in event.data.get("evidence", []))  # type: ignore[union-attr]
                c.print(f"  {mark} {event.message}  [dim]{ev}[/]")
            case "provider.fallback":
                c.print(f"[yellow]Model fallback:[/] {event.message}")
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
            case "qa.case":
                c.print(f"\n[bold cyan]Test case[/] {event.message}")
            case "qa.recheck":
                c.print(f"[magenta]Re-check[/] {event.message} (no model, same actions)")
            case "qa.result":
                colour = {"passed": "green", "failed": "red"}.get(
                    str(event.data.get("status", "")), "yellow"
                )
                c.print(f"[bold {colour}]Result[/] {event.message}")
            case _:
                c.print(f"[dim]{event.kind}: {event.message}[/]")
