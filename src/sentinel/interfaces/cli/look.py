"""How the terminal looks (ADR-050): every colour, sign, box and table in one place
(the logo's own colours are in ``logo``).

Each colour has one meaning: green is fine, amber wants a look, red failed, blue is the
person and what can be typed, grey is extra detail. A sign or a word always goes with it.
Only signs that the fonts of a Windows cmd window have are used; output to a file whose
encoding cannot hold them gets plain letters.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import NamedTuple

from rich import box
from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from sentinel.services.view import Cell, Fact, Standing, Tone, View

GOOD, WARN, BAD = "#12b85f", "#ffc247", "#ff6b5e"
YOU, QUIET, LINE = "#4fc3f7", "#8a8f8a", "#2f6b45"
BAR, BAR_BACK = "#d8f5df", "#12351f"
WIDEST = 100  # longer lines are hard to read, also in a wide window

_MEANS = {
    "green": GOOD,
    "yellow": WARN,
    "red": BAD,
    "cyan": YOU,
    "magenta": GOOD,
    "dim": QUIET,
}
THEME = Theme(
    {name: colour for name, colour in _MEANS.items()}
    | {f"bold {name}": f"bold {colour}" for name, colour in _MEANS.items()}
)
_TONES = {Tone.PLAIN: "", Tone.GOOD: GOOD, Tone.WARN: WARN, Tone.BAD: BAD, Tone.QUIET: QUIET}

_SIGNS = {"good": "√", "bad": "×", "warn": "!", "mark": "■", "bar": "│"}  # noqa: RUF001
_PLAIN_SIGNS = {"good": "ok", "bad": "x", "warn": "!", "mark": "*", "bar": "|"}
_MOVING = "▌▀▐▄"


def wake_colours() -> None:
    """Ask a Windows cmd window for full colours and moving lines. It can do both since
    Windows 10, but a program that does not ask may get 16 colours and no moving line.
    Called before the ``Console`` is made, which looks at this once."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.windll.kernel32
    kernel.GetStdHandle.restype = wintypes.HANDLE
    screen = wintypes.HANDLE(kernel.GetStdHandle(-11))  # standard output
    mode = wintypes.DWORD()
    if kernel.GetConsoleMode(screen, ctypes.byref(mode)):  # no: it is a file or a pipe
        kernel.SetConsoleMode(screen, mode.value | 0x0004)  # virtual terminal sequences


def _can_draw(console: Console) -> bool:
    return console.encoding.lower().startswith("utf")


def sign(console: Console, name: str) -> str:
    return (_SIGNS if _can_draw(console) else _PLAIN_SIGNS)[name]


def width(console: Console) -> int:
    return max(20, min(console.width - 1, WIDEST))


def speaker(name: str) -> str:
    """``you >`` in blue, ``sentinel >`` in green (markup)."""
    return f"[bold {YOU if name.startswith('you') else GOOD}]{escape(name)} >[/]"


def panel(console: Console, body: RenderableType, title: str, *, ask: bool = False) -> Panel:
    """The one kind of box. Amber when it needs an answer."""
    colour = WARN if ask else LINE
    return Panel(
        body,
        title=f"[bold {WARN if ask else GOOD}]{escape(title)}[/]",
        title_align="left",
        box=box.SQUARE,
        border_style=colour,
        padding=(0, 1),
        width=width(console),
    )


def table(*columns: str, title: str | None = None) -> Table:
    """A tidy table: a line under the headings, no grid."""
    return Table(
        *columns,
        title=title,
        title_justify="left",
        box=box.SIMPLE_HEAD,
        border_style=LINE,
        header_style=f"bold {GOOD}",
        title_style=f"bold {GOOD}",
        pad_edge=False,
    )


def _cell(console: Console, cell: Cell, *, signed: bool = False) -> Text:
    style = _TONES[cell.tone]
    name = {Tone.GOOD: "good", Tone.BAD: "bad", Tone.WARN: "warn"}.get(cell.tone, "")
    if cell.rating and name:
        name = "mark"
    lead = f"{sign(console, name)} " if signed and name else ""
    text = Text(lead + cell.text, style=style)
    if cell.note:
        text.append(f"\n{cell.note}", style=QUIET)
    return text


def _room(console: Console, facts: Sequence[Fact]) -> int:
    """What is left for a value beside the names, inside the box."""
    return width(console) - 4 - max((len(f.name) for f in facts), default=0) - 3


def view_box(console: Console, view: View) -> RenderableType:
    """The box; a path too long for it goes under it, whole, so it can be copied."""
    parts: list[RenderableType] = []
    if view.counts:
        counts = Text("    ").join(_cell(console, c, signed=True) for c in view.counts)
        counts.stylize("bold")
        parts.append(counts)
    room = _room(console, view.facts)
    outside = [f for f in view.facts if f.whole and len(f.value.text) > room]
    if inside := [f for f in view.facts if f not in outside]:
        grid = Table.grid(padding=(0, 3, 0, 0))
        grid.add_column(style=QUIET, no_wrap=True)
        grid.add_column(overflow="fold")
        for fact in inside:
            grid.add_row(fact.name, _cell(console, fact.value))
        parts.append(grid)
    lines = [Text(f"{f.name}: {f.value.text}", style=QUIET, overflow="ignore", no_wrap=True)
             for f in outside]  # fmt: skip
    return Group(panel(console, Group(*parts), view.title), *lines)


def view_table(console: Console, view: View) -> Table:
    made = table()
    made.width = width(console)
    for n, name in enumerate(view.columns):
        wide = n == view.wide
        made.add_column(name, ratio=1 if wide else None, no_wrap=not wide, overflow="fold")
    for row in view.rows:
        made.add_row(*(_cell(console, c, signed=n != view.wide) for n, c in enumerate(row)))
    return made


def module_line(console: Console, name: str) -> RenderableType:
    """The heading of a module: its name with a line to the right edge."""
    return Rule(Text(name, style=f"bold {GOOD}"), align="left", style=LINE)


def view_parts(console: Console, view: View) -> Iterator[RenderableType]:
    """One table per page, under a heading for each module. The narrow columns are as wide
    in every table, so that the pages line up."""
    every = [row for part in view.parts for row in part.rows]
    module = ""
    for part in view.parts:
        yield Text("")
        if part.module != module:
            module = part.module
            yield module_line(console, module)
        head = Text(part.page, style="bold")
        for count in part.counts:
            head.append("   ").append_text(_cell(console, count, signed=True))
        yield head
        made = view_table(console, view.model_copy(update={"rows": part.rows}))
        for n, column in enumerate(made.columns):
            if n != view.wide:
                column.min_width = max(
                    _cell(console, row[n], signed=True).cell_len for row in every
                )
        yield made


class Pick(NamedTuple):
    """One numbered option: its name, what it does and how much it is."""

    label: str
    about: str = ""
    size: str = ""
    best: bool = False


def pick_lines(console: Console, picks: Sequence[Pick], start: int = 1) -> Iterator[Text]:
    """Numbered options, always laid out the same way (ADR-050): the number and the name,
    how much it is in one column beside the names, and under it in grey what it does."""
    room = width(console)
    digits = len(str(start + len(picks) - 1))
    indent = " " * (digits + 4)  # under the name
    names = [Text(p.label, style="bold" if p.about or p.size else "") for p in picks]
    for name, p in zip(names, picks, strict=True):
        if p.best:
            name.append(" (my pick)", style=f"not bold {WARN}")
    column = max((n.cell_len for n, p in zip(names, picks, strict=True) if p.size), default=0)
    longest = max((len(p.size) for p in picks), default=0)
    beside = len(indent) + column + 3 + longest <= room  # else the size goes under the name
    for n, (name, p) in enumerate(zip(names, picks, strict=True), start):
        number = Text.assemble((f"  {n:>{digits}}) ", f"bold {YOU}"))
        if p.size and beside:
            name.append(" " * (column - name.cell_len + 3)).append(p.size, style="not bold")
        yield _hanging(console, number, name, indent)
        if p.size and not beside:
            yield Text(indent + p.size)
        if p.about:
            yield _hanging(console, Text(indent), Text(p.about, style=QUIET), indent)


def _hanging(console: Console, first: Text, body: Text, indent: str) -> Text:
    """``body`` after ``first``, its next lines starting under it."""
    lines = body.wrap(console, max(20, width(console) - len(indent)))
    return Text("\n" + indent, end="\n").join([first + lines[0], *lines[1:]]) if lines else first


def ask_box(
    console: Console, asks: str, facts: Sequence[tuple[str, str]], picks: Sequence[Pick]
) -> Panel:
    """The amber box: what Sentinel wants to do, the facts one under the other, then the
    answers in the same layout as every other list of options."""
    grid = Table.grid(padding=(0, 3, 0, 0))
    grid.add_column(style=QUIET, no_wrap=True)
    grid.add_column(overflow="fold")
    for name, value in facts:
        grid.add_row(name, Text(value))
    parts: list[RenderableType] = [Text(asks, style="bold")]
    if facts:
        parts += [Text(), grid]
    if picks:
        names = Table.grid(padding=(0, 3, 0, 0))
        names.add_column(no_wrap=True)
        names.add_column(style=QUIET, overflow="fold")
        for n, p in enumerate(picks, 1):
            names.add_row(Text.assemble((f"{n}) ", f"bold {YOU}"), (p.label, "bold")), p.about)
        parts += [Text(), names]
    return panel(console, Group(*parts), "Your OK is needed", ask=True)


# -- one line per step -------------------------------------------------------------------

# `/cart · button "Empty (2)" (#empty)`: the last bracket, after the element's name
_LOCATOR = re.compile(r'(?:" |^[^"]* )\((?P<it>.+)\)$')


def short_where(where: str) -> str:
    """The locator alone when there is one: the sentence already names the element."""
    found = _LOCATOR.search(where)
    return found.group("it") if found else where


def step_line(
    console: Console, mark: Text, said: str, where: str = "", note: Text | None = None
) -> Text:
    """The sign, what was done, how it went, and where in grey at the right edge. When
    room is short the grey part is cut, never the sentence; a long note gets its own line."""
    line = Text.assemble(mark, " ", said)
    if note is not None and not said:
        line, note = line.append_text(note), None
    if not console.is_terminal:  # a file keeps everything, on one line
        if note is not None:
            line.append("  ").append_text(note)
        return line.append(f"  {where}", style=QUIET) if where else line
    room = width(console)
    under = note is not None and line.cell_len + note.cell_len + 2 > room
    if note is not None and not under:
        line.append("  ").append_text(note)
    left = room - line.cell_len - 2
    where = short_where(where)
    if where and left >= min(12, len(where)):
        grey = Text(where, style=QUIET)
        grey.truncate(left, overflow="ellipsis" if _can_draw(console) else "crop")
        line.append(" " * (room - line.cell_len - grey.cell_len)).append_text(grey)
    if note is not None and under:
        line.append("\n  ").append_text(note)
    return line


# -- the bar at the bottom ---------------------------------------------------------------


def standing_parts(at: Standing) -> tuple[list[str], str]:
    left = [p for p in (at.project, at.site, at.role) if p] or ["no project open"]
    bugs = f"{at.open_bugs} open bug{'' if at.open_bugs == 1 else 's'}" if at.project else ""
    return left, bugs


def bar_text(left: Sequence[str], right: str, room: int, divider: str = "│") -> str:
    """One line, exactly ``room`` wide: ``left`` parts, then ``right`` at the edge. In a
    narrow window the right part goes first."""
    start = f" {f'  {divider}  '.join(left)}"
    if len(start) + len(right) + 3 > room:
        right = ""
    if len(start) > room:
        start = start[:room]
    end = f"{right} " if right else ""
    return start + " " * (room - len(start) - len(end)) + end


class Working:
    """What moves on screen during a run: the step being done and a bar with the time.

    Only in a real terminal; elsewhere nothing moves and only finished steps are printed.
    ``paused`` takes it away while a question is asked or an answer is being written."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._console: Console | None = None
        self._live: Live | None = None
        self._began = 0.0
        self._hint = ""
        self.steps = 0
        self.now: tuple[str, str] | None = None  # the step being done, and where
        self.stopping = False
        self.typing = ""  # what the person is typing to Sentinel while it works

    @contextmanager
    def on(self, console: Console, hint: str = "") -> Iterator[None]:
        with self._lock:
            self._console, self._hint = console, hint
            self._began, self.steps, self.now, self.stopping = time.monotonic(), 0, None, False
            self.typing = ""
        self.show()
        try:
            yield
        finally:
            self.hide()
            with self._lock:
                self._console = None
                left, self.now = self.now, None
            if left is not None:  # it broke off in the middle of a step
                mark = Text(sign(console, "warn"), style=WARN)
                note = Text("not finished", style=WARN)
                console.print(step_line(console, mark, left[0], left[1], note), soft_wrap=True)

    @property
    def shown(self) -> bool:
        return self._live is not None

    def show(self) -> None:
        with self._lock:
            c = self._console
            if (
                self._live
                or c is None
                or not c.is_terminal
                or c.legacy_windows
                or c.is_dumb_terminal
            ):
                return
            self._live = Live(
                self, console=c, refresh_per_second=4, transient=True, vertical_overflow="crop"
            )
            self._live.start(refresh=True)

    def hide(self) -> None:
        with self._lock:
            live, self._live = self._live, None
        if live is not None:  # outside the lock: its drawing thread may be waiting for it
            live.stop()

    @contextmanager
    def paused(self) -> Iterator[None]:
        self.hide()
        try:
            yield
        finally:
            self.show()

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        now, steps, spent = self.now, self.steps, time.monotonic() - self._began
        moving = _MOVING[int(spent * 4) % 4] if _can_draw(console) else "*"
        if now is not None:
            yield step_line(console, Text(moving, style=GOOD), now[0] + " ...", now[1])
        yield Text()
        if self.typing:
            yield Text.assemble(
                ("you > ", f"bold {YOU}"), self.typing[-(width(console) - 8) :], "_"
            )
        left = [f"{moving} {'Working' if steps else 'Thinking'}"]
        if steps:
            left.append(f"step {steps}")
        left.append(f"{int(spent) // 60}:{int(spent) % 60:02}")
        right = "Stopping after this step" if self.stopping else self._hint
        text = bar_text(left, right, width(console), sign(console, "bar"))
        yield Text(text, style=f"{BAR} on {BAR_BACK}", no_wrap=True)


WORKING = Working()
