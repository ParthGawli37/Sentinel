"""CLI implementations of the ports: Rich output and terminal prompts."""

from __future__ import annotations

import sys
import threading
from urllib.parse import urlparse

from rich.console import Console
from rich.markup import escape
from rich.text import Text

from sentinel.interfaces.cli.look import (
    BAD,
    GOOD,
    QUIET,
    WARN,
    WORKING,
    YOU,
    Pick,
    ask_box,
    sign,
    speaker,
    step_line,
)  # fmt: skip
from sentinel.interfaces.cli.typed import typed
from sentinel.interfaces.cli.writer import AnswerWriter
from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressEvent
from sentinel.services.steer import yes_or_no

# Set while a question is on screen, so the Esc watcher (app.py) leaves the keys alone.
ASKING = threading.Event()
# /details on: also show the technical view of each step (tool, arguments, evidence IDs).
DETAILS = threading.Event()


_ALWAYS = ("3", "a", "always", "yes always", "yes, always")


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
            with WORKING.paused():
                # A question about one piece of work has no "always": it is asked once.
                answer = self._ask(request, "" if request.permission == "review" else host)
            if answer == "a":
                self._always.add(key)
            allowed = answer in ("y", "a")
            return ApprovalDecision.ALLOW if allowed else ApprovalDecision.DENY

    def _ask(self, request: ApprovalRequest, host: str) -> str:
        """The question in the one amber box, then the answer on the typing line. ``host``
        is the site or app that "yes, always" would be for, "" when there is none."""
        c = self._console
        picks = [
            Pick("Yes", "Do it this one time." if host else "Start now."),
            Pick("No", "Nothing happens. Enter alone means No."),
        ]
        change = 'Or say it your way: "yes, but ..." or what to do differently.'
        if host:
            picks.append(Pick("Always", f"Yes to all like this on {host} until I close Sentinel."))
        asks, facts = approval_parts(request)
        c.print()
        c.print(ask_box(c, asks, facts, [] if self._assume_no else picks))
        if self._assume_no:
            c.print(f"[{BAD}]Not done[/]: nobody is here to say yes.")
            return "n"
        c.print(f"[{QUIET}]{change}[/]")
        while True:
            said = self._line()
            if said is None or not said:
                return "n"
            if host and said.lower().rstrip(".!") in _ALWAYS:
                return "a"
            answer, added = yes_or_no(said)
            if answer is None and len(said.split()) < 2:
                c.print(f"[{BAD}]Please answer yes or no[/], or say what to do differently.")
                continue
            request.added = added  # words with a yes go along; without one they are a change
            return "y" if answer else "n"

    def _line(self) -> str | None:
        """What the person types to a question. Esc there is a no, never an error;
        Ctrl+C only copies (ADR-063)."""
        ASKING.set()
        try:
            if self._console.is_terminal and sys.stdin.isatty():
                return typed([(f"bold {YOU}", "you >"), ("", " ")], esc="no").strip()
            return self._console.input(f"{speaker('you')} ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        finally:
            ASKING.clear()
            self._console.print()

    def ask(self, question: str) -> str | None:
        """Sentinel's own question in the middle of its work (ADR-061)."""
        if self._assume_no:
            return None
        with self._lock, WORKING.paused():
            self._console.print(f"\n{speaker('sentinel')} {escape(question)}")
            self._console.print(f"[{QUIET}]I wait for your answer. Enter alone: I decide.[/]")
            return self._line() or None


_ENV_WORDS = {"production": "live", "staging": "test", "local": "local"}


def approval_parts(request: ApprovalRequest) -> tuple[str, list[tuple[str, str]]]:
    """``Sentinel wants to click button "Delete invoice" on your test site.`` and the facts
    to decide on: what it does, how much, where (page address and locator, ADR-026)."""
    action = request.plain or request.action.replace("_", " ")
    action = action[:1].lower() + action[1:]
    env = request.site
    if not env and request.permission != "review":  # one step: its reason names the site
        env = next((w for k, w in _ENV_WORDS.items() if k in request.reason), "")
    site = f" on your {env} site" if env else ""
    effect = request.effect.removeprefix("it ")
    # What the target says is already there in plain words when the request has a detail.
    where = request.where or ("" if request.plain and request.detail else request.target)
    facts = [
        ("What it does", effect[:1].upper() + effect[1:]),
        ("Exactly", request.detail),
        ("How much", request.size),
        ("Where", where),
        ("Details", f"{request.action}: {request.reason}" if DETAILS.is_set() else ""),
    ]
    return f"Sentinel wants to {action}{site}.", [(n, v) for n, v in facts if v]


def step_outcome(event: ProgressEvent) -> tuple[str, str]:
    """How a step went: ("good", ""), ("warn", "the total did not load") when the page shows
    problems or the step was skipped, or ("bad", "failed: ..."). Falls back to the old
    wording for events without an outcome."""
    text = str(event.data.get("outcome") or "")
    if not text:
        if event.data.get("ok"):
            text = "done"
        elif event.message.startswith(("Done:", "Now on page")):
            text = "page shows problems"
        else:
            text = "failed: " + event.message.splitlines()[0][:120] if event.message else "failed"
    if text == "done":
        return "good", ""
    return ("warn" if text.startswith(("page shows", "skipped")) else "bad"), text


_SIGN_COLOURS = {"good": GOOD, "warn": WARN, "bad": BAD}


class ConsoleProgressSink:
    """Progress on screen: one line for each finished step (ADR-050). The step being done
    moves at the bottom of a real terminal (``WORKING``)."""

    def __init__(self, console: Console) -> None:
        self._console = console
        self.speaking = False  # a chat answer is being written on screen (ADR-040)
        self._writer = AnswerWriter(console)
        self._step = ("", "")  # what is being done, and where

    def _heading(self, what: str, message: str, colour: str = GOOD) -> None:
        self._console.print(f"\n[bold {colour}]{what}[/] {escape(message)}", soft_wrap=True)

    def _detail(self, message: str) -> None:
        self._console.print(f"  [{QUIET}]{escape(message)}[/]", soft_wrap=True)

    def _finished(self, event: ProgressEvent) -> None:
        c = self._console
        (said, where), self._step = self._step, ("", "")
        WORKING.now = None
        how, note = step_outcome(event)
        colour = _SIGN_COLOURS[how]
        c.print(
            step_line(
                c,
                Text(sign(c, how), style=colour),
                said or ("Done" if not note else ""),
                where,
                Text(note, style=colour) if note else None,
            ),
            soft_wrap=True,
        )

    def stop_speaking(self) -> None:
        """The answer is complete: write what was held back and end its line."""
        if self.speaking:
            self.speaking = False
            self._writer.end()

    def publish(self, event: ProgressEvent) -> None:
        c = self._console
        if event.kind == "chat.delta":
            if not self.speaking:
                self.speaking = True
                WORKING.hide()  # the answer is written in its place
                c.print()
                c.print(speaker("sentinel"), end=" ")
                self._writer = AnswerWriter(c, len("sentinel > "))
            self._writer.feed(event.message)
            return
        if self.speaking:  # something else to show: end the line being written first
            self.stop_speaking()
            WORKING.show()
        match event.kind:
            case "task.planning":
                pass  # the bar says it is thinking
            case "task.plan":
                self._heading("Plan", "")
                self._detail((event.message or "(no plan)").replace("\n", "\n  "))
                c.print()
            case "plan.part":
                n, total = event.data.get("n"), event.data.get("total")
                self._heading(f"Part {n} of {total}", event.message)
            case "task.playbook":
                self._detail(f"Following my playbook: {event.message}")
            case "step.started":
                plain = str(event.data.get("plain") or event.message.replace("_", " "))
                self._step = (plain, str(event.data.get("where") or ""))
                WORKING.steps += 1
                WORKING.now = self._step
                if DETAILS.is_set():
                    self._detail(f"{event.message} {event.data.get('arguments', '')}")
            case "step.finished":
                self._finished(event)
                if DETAILS.is_set():
                    ev = ", ".join(str(e) for e in event.data.get("evidence", []))  # type: ignore[union-attr]
                    self._detail(f"{event.message[:200]}{'  ' + ev if ev else ''}")
            case "task.steered":
                c.print(f"[{GOOD}]Got it[/], from the next step on: {escape(event.message)}")
            case "task.says":
                c.print(f"{speaker('sentinel')} {escape(event.message)}")
            case "provider.fallback":
                pass  # switching models is quiet (ADR-021); the answer line names the model
            case "chat.thinking":
                c.print(f"[dim]· thinking it through with {event.message or 'my best model'}[/]")
            case "provider.backup":
                c.print(f"[{QUIET}]· model: {event.message}[/]")
            case "task.finished":
                pass
            case "watch.run":
                c.print(f"\n[bold {GOOD}]{event.at:%H:%M}[/] scheduled run: {event.message}")
            case "watch.done":
                paused = f" [{BAD}](schedule paused after repeated failures)[/]"
                c.print(
                    f"[bold]{event.at:%H:%M}[/] {event.message}"
                    + (paused if event.data.get("paused") else "")
                )
                if event.data.get("report"):
                    c.print(f"  report: {event.data['report']}")
            case "qa.designed":
                self._heading("New test cases", "")
                self._detail(event.message.replace("\n", "\n  "))
            case "qa.suite":
                self._heading("Suite", event.message)
            case "automation.step":
                self._heading("Automation", event.message)
            case "qa.case":
                self._heading("Test case", event.message)
            case "qa.recheck":
                self._heading("Re-check", f"{event.message} (no model, same actions)")
            case "qa.result":
                how = {"passed": "good", "failed": "bad"}.get(
                    str(event.data.get("status", "")), "warn"
                )
                mark = f"[bold {_SIGN_COLOURS[how]}]{sign(c, how)} Result[/]"
                c.print(f"{mark} {escape(event.message)}", soft_wrap=True)
            case "investigate.step":
                self._heading("Investigating", event.message)
            case "reading.step":
                n, total = event.data.get("n"), event.data.get("total")
                self._detail(f"Reading {event.message}, part {n} of {total}")
            case "research.step":
                self._detail(f"Looking it up online: {event.message}")
            case "document.step":
                self._detail(f"{event.message}...")
            case "document.wait":
                self._detail(event.message)
            case "bug.check":
                self._heading("Checking", event.message)
            case "bug.look" | "replay.step":
                self._detail(event.message)
            case "app.step":
                c.print(f"[bold {GOOD}]App[/] {escape(event.message)}", soft_wrap=True)
            case "explore.map":
                self._heading("Explore", f"{event.message} (whole menu, in order)")
            case "explore.item":
                self._heading("Explore", event.message)
            case "auto.stage":
                self._heading(f"{event.at:%H:%M} Auto", event.message)
            case "auto.blocked":
                c.print(f"[bold {BAD}]Blocked[/] {escape(event.message)} (moving on)")
            case "auto.round":
                self._heading(f"{event.at:%H:%M} Repeat run", event.message)
            case "auto.finished" | "auto.stopped":
                c.print(f"[bold]Autonomous run {event.message}[/]")
            case _:
                c.print(f"[{QUIET}]{event.kind}: {event.message}[/]")
