"""CLI implementations of the ports: Rich output and terminal prompts."""

from __future__ import annotations

import threading
from urllib.parse import urlparse

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt

from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressEvent

# Set while a question is on screen, so the Esc watcher (app.py) leaves the keys alone.
ASKING = threading.Event()
# /details on: also show the technical view of each step (tool, arguments, evidence IDs).
DETAILS = threading.Event()


class ConsoleApprovalPort:
    """Asks in the terminal: y (yes, once), n (no) or a (yes to every request like this
    one, same kind of action on the same site, until the program ends)."""

    def __init__(self, console: Console, assume_no: bool = False) -> None:
        self._console = console
        self._assume_no = assume_no
        self._lock = threading.Lock()
        self._always: set[tuple[str, str]] = set()

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        host = urlparse(request.target).hostname or request.target
        key = (request.permission, host)
        with self._lock:
            if key in self._always:
                return ApprovalDecision.ALLOW
            self._console.print(approval_text(request))
            if self._assume_no:
                self._console.print("  [red]Not done[/]: nobody is here to say yes.")
                return ApprovalDecision.DENY
            ASKING.set()
            try:
                answer = Prompt.ask(
                    f"  [bold]1[/] Yes, once  [bold]2[/] No  [bold]3[/] Yes, for {escape(host)}"
                    " until I close Sentinel",
                    choices=["1", "2", "3", "y", "n", "a"],
                    default="2",
                    show_choices=False,
                    console=self._console,
                )
            finally:
                ASKING.clear()
            if answer in ("3", "a"):
                self._always.add(key)
            allowed = answer in ("1", "3", "y", "a")
            return ApprovalDecision.ALLOW if allowed else ApprovalDecision.DENY


_ENV_WORDS = {"production": "live", "staging": "test", "local": "local"}


def approval_text(request: ApprovalRequest) -> str:
    """``Sentinel wants to click button "Delete invoice" on your test site. This deletes
    data.`` plus a dim line with the page address and locator (ADR-026)."""
    action = request.plain or request.action.replace("_", " ")
    action = action[:1].lower() + action[1:]
    env = next((w for k, w in _ENV_WORDS.items() if k in request.reason), "")
    site = f" on your {env} site" if env else ""
    text = f"[bold yellow]Sentinel wants to {escape(action)}{site}.[/]"
    if request.effect:
        effect = request.effect.removeprefix("it ")
        text += f" This {escape(effect)}."
    where = request.where or request.target
    if where:
        text += f"\n  [dim]{escape(where)}[/]"
    if DETAILS.is_set():
        text += f"\n  [dim]{escape(request.action)}: {escape(request.reason)}[/]"
    return text


def step_outcome(event: ProgressEvent) -> str:
    """``done`` in green; ``page shows problems: ...`` in yellow; ``skipped``/``failed``
    in red. Falls back to the old wording for events without an outcome."""
    text = str(event.data.get("outcome") or "")
    if not text:
        if event.data.get("ok"):
            text = "done"
        elif event.message.startswith(("Done:", "Now on page")):
            text = "page shows problems"
        else:
            text = "failed: " + event.message.splitlines()[0][:120] if event.message else "failed"
    colour = (
        "green"
        if text == "done"
        else "yellow"
        if text.startswith(("page shows", "skipped"))
        else "red"
    )
    return f"[{colour}]{escape(text)}[/]"


class ConsoleProgressSink:
    def __init__(self, console: Console) -> None:
        self._console = console
        self.speaking = False  # a chat answer is being written on screen (ADR-040)

    def publish(self, event: ProgressEvent) -> None:
        c = self._console
        if event.kind == "chat.delta":
            if not self.speaking:
                self.speaking = True
                c.print("[bold green]sentinel>[/]")
            c.print(event.message, end="", markup=False, highlight=False, soft_wrap=True)
            return
        if self.speaking:  # something else to show: end the line being written first
            self.speaking = False
            c.print()
        match event.kind:
            case "task.planning":
                c.print("[dim]Planning...[/]")
            case "task.plan":
                c.print(Panel(event.message or "(no plan)", title="Plan", expand=False))
            case "step.started":
                plain = str(event.data.get("plain") or event.message.replace("_", " "))
                c.print(f"[cyan]>[/] {escape(plain)} ...", soft_wrap=True)
                where = str(event.data.get("where") or "")
                if where:
                    c.print(f"    [dim]{escape(where)}[/]", soft_wrap=True)
                if DETAILS.is_set():
                    c.print(f"    [dim]{event.message} {event.data.get('arguments', '')}[/]")
            case "step.finished":
                c.print(f"  {step_outcome(event)}", soft_wrap=True)
                if DETAILS.is_set():
                    ev = ", ".join(str(e) for e in event.data.get("evidence", []))  # type: ignore[union-attr]
                    first = escape(event.message[:200])
                    c.print(f"    [dim]{first}{'  ' + ev if ev else ''}[/]", soft_wrap=True)
            case "provider.fallback":
                pass  # switching models is quiet (ADR-021); the answer line names the model
            case "chat.thinking":
                c.print(f"[dim]· thinking it through with {event.message or 'my best model'}[/]")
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
            case "investigate.step":
                c.print(f"\n[bold magenta]Investigating[/] {escape(event.message)}", soft_wrap=True)
            case "research.step":
                c.print(f"[dim]Looking it up online: {escape(event.message)}[/]", soft_wrap=True)
            case "document.step":
                c.print(f"[dim]{escape(event.message)}...[/]")
            case "document.wait":
                c.print(f"  [dim]{escape(event.message)}[/]")
            case "bug.check":
                c.print(f"\n[bold magenta]Checking[/] {escape(event.message)}", soft_wrap=True)
            case "bug.look":
                c.print(f"  [dim]{escape(event.message)}[/]")
            case "replay.step":
                c.print(f"  [dim]{escape(event.message)}[/]")
            case "app.step":
                c.print(f"[bold green]App[/] {escape(event.message)}", soft_wrap=True)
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
