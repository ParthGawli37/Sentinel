"""ADR-050: the terminal's look: one line per step, one box, a status bar, plain in a file."""

from __future__ import annotations

import io
import time

import pytest
from rich.console import Console
from rich.text import Text

from sentinel.interfaces.cli import look
from sentinel.interfaces.cli.look import WORKING, bar_text, short_where, step_line
from sentinel.interfaces.cli.ports import ConsoleApprovalPort, ConsoleProgressSink
from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressEvent
from sentinel.services.view import Cell, Fact, Standing, Tone, View

WHERE = '/cart · button "Empty cart" (#empty-cart)'


def _screen(width: int = 80, old_windows: bool = False) -> tuple[Console, io.StringIO]:
    # The kind of window is said here: Rich asks Windows for it, and a build server has none.
    out = io.StringIO()
    console = Console(
        file=out,
        width=width,
        force_terminal=True,
        color_system=None,
        legacy_windows=old_windows,
    )
    return console, out


def _started(plain: str, where: str = "") -> ProgressEvent:
    return ProgressEvent(
        kind="step.started", message="browser_click", data={"plain": plain, "where": where}
    )


def test_where_is_the_locator_alone_and_is_cut_before_the_sentence() -> None:
    assert short_where(WHERE) == "#empty-cart" and short_where("/cart") == "/cart"
    assert short_where('/a · link "X" (a:has-text("X (1)"))') == 'a:has-text("X (1)")'
    console, _ = _screen(60)
    said = "Click the button"
    line = step_line(console, Text("√"), said, "/a/very/long/address/that/does/not/fit/on/it")
    assert said in line.plain and line.plain.endswith("…") and line.cell_len == 59
    full = step_line(console, Text("√"), "x" * 80, "/cart")
    assert "x" * 80 in full.plain and "/cart" not in full.plain
    note = step_line(console, Text("!"), said, "/cart", Text("n" * 50))
    assert note.plain.splitlines()[1] == "  " + "n" * 50


def test_the_bar_is_exactly_as_wide_as_asked() -> None:
    left, right = look.standing_parts(
        Standing(project="shop", site="test site", role="Tenant", open_bugs=1)
    )
    assert right == "1 open bug"
    for room in (20, 38, 60, 100):
        assert len(bar_text(left, right, room)) == room
    assert "1 open bug" in bar_text(left, right, 60) and "open" not in bar_text(left, right, 38)
    assert look.standing_parts(Standing()) == (["no project open"], "")


def test_the_running_step_moves_only_in_a_real_terminal() -> None:
    console, out = _screen()
    sink = ConsoleProgressSink(console)
    with WORKING.on(console, "Esc stops after this step"):
        assert WORKING.shown
        sink.publish(_started("Open the cart", "/cart"))
        time.sleep(0.4)
        assert "Working" in out.getvalue() and "step 1" in out.getvalue()
        sink.publish(ProgressEvent(kind="step.finished", data={"outcome": "done"}))
        sink.publish(ProgressEvent(kind="chat.delta", message="Hello"))
        assert not WORKING.shown  # the answer is written in its place
        sink.publish(_started("Click Save"))
    assert not WORKING.shown and "√ Open the cart" in out.getvalue()
    assert "! Click Save  not finished" in out.getvalue()

    plain = io.StringIO()
    with WORKING.on(Console(file=plain)):
        assert not WORKING.shown
    assert plain.getvalue() == ""


def test_nothing_moves_in_an_old_windows_console() -> None:
    console, _ = _screen(old_windows=True)
    with WORKING.on(console):
        assert not WORKING.shown


def test_the_question_takes_the_moving_line_away(monkeypatch: pytest.MonkeyPatch) -> None:
    console, out = _screen()
    seen: list[bool] = []

    def answer(*_args: object, **_kw: object) -> str:
        seen.append(WORKING.shown)
        return "1"

    monkeypatch.setattr("rich.console.input", answer, raising=False)
    monkeypatch.setattr(console, "input", answer)
    ask = ApprovalRequest(
        action="browser_click", target="https://shop.test", permission="delete",
        plain='Click "Empty cart"', effect="it deletes data", where=WHERE,
    )  # fmt: skip
    with WORKING.on(console):
        assert ConsoleApprovalPort(console).request(ask) is ApprovalDecision.ALLOW
        assert WORKING.shown  # back again
    assert seen == [False]
    assert "Your OK is needed" in out.getvalue() and "Deletes data" in out.getvalue()


def test_a_file_that_cannot_hold_the_signs_gets_letters() -> None:
    raw = io.BytesIO()
    file = io.TextIOWrapper(raw, encoding="cp1252")  # a redirected Windows console
    console = Console(file=file, width=80)
    sink = ConsoleProgressSink(console)
    sink.publish(_started("Open the cart", "/cart"))
    sink.publish(ProgressEvent(kind="step.finished", data={"outcome": "done"}))
    console.print(look.view_box(console, View(text="t", title="Run", counts=[
        Cell(text="1 passed", tone=Tone.GOOD), Cell(text="1 failed", tone=Tone.BAD)
    ])))  # fmt: skip
    file.flush()
    text = raw.getvalue().decode("cp1252")
    assert "ok Open the cart  /cart" in text and "ok 1 passed    x 1 failed" in text


def test_a_table_keeps_every_word_in_a_narrow_window() -> None:
    view = View(
        text="t", columns=["Bug", "What is wrong"], wide=1,
        rows=[[Cell(text="BUG-01"), Cell(text="The cart total stays empty after a product")]],
    )  # fmt: skip
    console, out = _screen(40)
    console.print(look.view_table(console, view))
    words = out.getvalue().split()
    assert {"BUG-01", "total", "product"} <= set(words)
    assert all(len(line) <= 40 for line in out.getvalue().splitlines())


def test_a_long_path_is_kept_whole_under_the_box() -> None:
    path = "C:\\Users\\someone\\AppData\\Local\\Sentinel\\projects\\shop\\reports\\index.html"
    view = View(text="t", title="Run", counts=[Cell(text="1 passed", tone=Tone.GOOD)], facts=[
        Fact(name="Report", value=Cell(text=path), whole=True),
        Fact(name="Project", value=Cell(text="shop")),
    ])  # fmt: skip
    console, out = _screen(60)
    console.print(look.view_box(console, view), soft_wrap=True)
    lines = out.getvalue().splitlines()
    assert f"Report: {path}" in lines and max(map(len, lines[:4])) == 59


def test_every_option_says_what_it_is_and_how_much() -> None:
    picks = [
        look.Pick("Check BUG-02 again", "The total does not change.", "1 bug", best=True),
        look.Pick("Run them all", "I click and type on the site.", "8 cases, about 12 min"),
        look.Pick("Leave it"),
    ]
    lines = [str(t) for t in look.pick_lines(Console(width=80), picks)]
    assert lines == [
        "  1) Check BUG-02 again (my pick)   1 bug",
        "     The total does not change.",
        "  2) Run them all                   8 cases, about 12 min",
        "     I click and type on the site.",
        "  3) Leave it",
    ]
    narrow = [str(t) for t in look.pick_lines(Console(width=40), picks[1:2])]
    assert narrow[0].startswith("  1) Run them all") and all(
        len(part) < 40 for line in narrow for part in line.split("\n")
    )


def test_a_question_about_one_run_offers_no_always(monkeypatch: pytest.MonkeyPatch) -> None:
    console, out = _screen()
    monkeypatch.setattr(console, "input", lambda *_a, **_k: "1")
    ask = ApprovalRequest(
        action="run the suite", target="Smoke", permission="review",
        plain="run the suite Smoke", effect="clicks and types on test sites", size="8 cases",
    )  # fmt: skip
    assert ConsoleApprovalPort(console).request(ask) is ApprovalDecision.ALLOW
    shown = out.getvalue()
    assert "How much" in shown and "8 cases" in shown and "2) " in shown and "3) " not in shown
