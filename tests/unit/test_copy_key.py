"""28 Dec: "ctrl+C gets in the way of copy". It neither closes the chat, nor answers a
question, nor stops a run at a Windows keyboard (ADR-063)."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
import typer
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import PipeInput, create_pipe_input
from prompt_toolkit.output import DummyOutput

import sentinel.interfaces.cli.app as cli
from sentinel.interfaces.cli.typed import CopyKey, typed


@pytest.fixture
def keyboard() -> Iterator[PipeInput]:
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        yield keys


def test_the_chat_line_stays_open_and_keeps_its_text(keyboard: PipeInput) -> None:
    keyboard.send_text("\x03check \x03bills\r")
    assert cli._read_line("you", cli.LineReader()) == "check bills"


def test_a_question_is_not_answered_by_it(keyboard: PipeInput) -> None:
    keyboard.send_text("\x03yes\r")
    assert typed("you > ") == "yes"


def test_a_question_from_a_run_thread(keyboard: PipeInput) -> None:
    import asyncio
    import contextvars

    got: list[str] = []

    async def in_a_loop() -> None:  # as in a run, where the browser keeps one open
        got.append(typed("you > "))

    keyboard.send_text("\x03yes\r")
    context = contextvars.copy_context()
    worker = threading.Thread(target=lambda: context.run(asyncio.run, in_a_loop()))
    worker.start()
    worker.join(10)
    assert got == ["yes"]


def test_esc_leaves_a_question(keyboard: PipeInput, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    keyboard.send_text("half a password\x1b")
    with pytest.raises(typer.Abort):
        cli._ask_line("Password", secret=True)


def test_the_note_goes_when_typing_goes_on(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    line = SimpleNamespace(text="check")
    app = SimpleNamespace(current_buffer=line)
    monkeypatch.setattr("sentinel.interfaces.cli.typed.get_app", lambda: app)
    copy = CopyKey("Esc = no.")
    assert copy.note() == ""
    copy._at = "check"  # pyright: ignore[reportPrivateUsage]
    assert copy.note() == "Ctrl+C copies the text you select. Esc = no."
    line.text = "check b"
    assert copy.note() == ""
