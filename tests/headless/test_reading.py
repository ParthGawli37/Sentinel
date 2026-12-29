"""ADR-059 and ADR-060: long things are read in pieces, and code is shown as written."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from docx import Document
from rich.console import Console

from sentinel.core.errors import NotFoundError
from sentinel.core.plain import clean_text, speakable
from sentinel.interfaces.cli.writer import AnswerWriter
from sentinel.llm import FakeLLM
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.chat import AnswerStream
from sentinel.services.reading import PIECE, Read, ReadingService, asks_again, to_read
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_plan_first import _Talk


def _log(path: Path, lines: int, at: int = 0) -> Path:
    rows = [f"10:00 worker {chr(97 + i % 26) * 9} did job {i}" for i in range(1, lines + 1)]
    if at:
        rows[at - 1] = "10:41 ERROR payment service timeout after 30 s"
    path.write_text("\n".join(rows), encoding="utf-8")
    return path


def _read(path: Path, question: str = "why did it fail?", *replies: str) -> tuple[Read, FakeLLM]:
    llm = FakeLLM(list(replies))

    def ask(prompt: str) -> str:
        from sentinel.llm.types import Message

        return llm.complete([Message(role="user", content=prompt)], []).message.content

    return ReadingService(["hunter2secret"]).read(
        path, question, ask, cancel=CancellationToken()
    ), llm


def test_a_short_file_is_given_whole_with_secrets_masked(tmp_path: Path) -> None:
    path = tmp_path / "app.log"
    path.write_text("login ok hunter2secret\npassword=abcd1234 token: 'zzzz9999'\n", "utf-8")
    got, llm = _read(path)
    assert got.whole and not llm.requests and got.covered == "I read all of app.log (2 lines)."
    assert "1| login ok" in got.found
    for secret in ("hunter2secret", "abcd1234", "zzzz9999"):
        assert secret not in got.found


def test_a_long_file_is_read_in_pieces_and_made_up_lines_are_dropped(tmp_path: Path) -> None:
    path = _log(tmp_path / "app.log", 1000, at=5)
    got, llm = _read(path, "why?", "[5] ERROR payment timeout\n[99999] made up", "NOTHING")
    assert len(llm.requests) > 1 and not got.whole
    assert got.notes == ["- line 5: ERROR payment timeout"]
    assert "(1,000 lines)" in got.covered


def test_too_much_keeps_what_matters_and_says_what_was_left_out(tmp_path: Path) -> None:
    path = _log(tmp_path / "big.log", 30_000, at=29_000)
    got, llm = _read(path, "what about the payment?")
    sent = "".join(r[0].content for r in llm.requests)
    assert "29000| 10:41 ERROR payment" in sent and len(llm.requests) <= 26
    assert "of the 30,000 lines" in got.covered and "left out" in got.covered
    assert all(len(r[0].content) < PIECE + 3000 for r in llm.requests)


def test_a_folder_is_read_file_by_file_without_the_noise(tmp_path: Path) -> None:
    code = tmp_path / "code"
    (code / "node_modules").mkdir(parents=True)
    (code / "node_modules" / "x.js").write_text("noise", "utf-8")
    (code / "login.py").write_text("def login():\n    pass", "utf-8")
    (code / "pay.py").write_text("def pay():\n    pass", "utf-8")
    got, _ = _read(code)
    assert "== login.py" in got.found and "== pay.py" in got.found and "noise" not in got.found


def test_word_json_and_missing_files(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("A discount is at most 100.")
    doc.add_table(rows=1, cols=2).rows[0].cells[0].text = "Role"
    doc.save(str(tmp_path / "spec.docx"))
    assert "at most 100" in _read(tmp_path / "spec.docx")[0].found
    (tmp_path / "a.json").write_text(json.dumps({"a": 1, "b": 2}), "utf-8")
    assert '3|  "b": 2' in _read(tmp_path / "a.json")[0].found
    with pytest.raises(NotFoundError):
        _read(tmp_path / "gone.log")
    (tmp_path / "bad.docx").write_text("no", "utf-8")
    with pytest.raises(NotFoundError):
        _read(tmp_path / "bad.docx")


def test_which_messages_ask_to_read(tmp_path: Path) -> None:
    log = tmp_path / "a.log"
    log.write_text("x", "utf-8")
    assert to_read(f"{log}") == log and to_read(f'"{log}" why did it fail?') == log
    assert to_read(f"read {tmp_path / 's.docx'}, what is unclear?") == tmp_path / "s.docx"
    assert to_read(f"look in {tmp_path}: where is the login?") == tmp_path
    for other in (
        f"{tmp_path / 'about.md'}",
        f"{tmp_path / 's.docx'}",
        f"use my cases {tmp_path / 's.docx'}",
        f"{tmp_path / 'my-way.md'} is a playbook",
        "check https://shop.test/a/b.html",
        "open the /login page",
        "is it on and/or off?",
    ):
        assert to_read(other) is None, other
    assert asks_again("and in the log, who logged in?") and not asks_again("open the file menu")


def test_the_chat_answers_from_the_file_and_reads_it_again(tmp_path: Path) -> None:
    _shop(tmp_path)
    log = tmp_path / "app.log"
    log.write_text("10:41 ERROR payment timeout", "utf-8")
    talk = _Talk(tmp_path, "The payment service did not answer (line 1).", "Nobody did.")
    reply = talk.say(f"{log} why did the save fail?")
    assert (
        reply.text.startswith("The payment service")
        and "I read all of app.log (1 line)" in reply.text
    )
    assert "1| 10:41 ERROR payment timeout" in talk.llm.requests[0][-1].content
    assert "Nobody did." in talk.say("and in the log, who logged in?").text
    assert "ERROR payment" in talk.llm.requests[1][-1].content and not talk.ask.asked


CODE = "```python\n# find  it\ndef find(**kw):\n    return {\n        'a..b': kw,\n    }\n```"


def test_code_in_an_answer_is_not_changed() -> None:
    text = f"Here it is:\n{CODE}\n**Run** it with pytest."
    for cleaned in (speakable(text), clean_text(speakable(text))):
        assert CODE in cleaned and "**Run**" not in cleaned


def test_code_is_streamed_and_written_as_it_is() -> None:
    text = f"Here it is:\n\n{CODE}\n\nRun it with pytest."
    parts: list[str] = []
    stream = AnswerStream(parts.append, "")
    out = io.StringIO()
    writer = AnswerWriter(Console(file=out, width=60, color_system=None))
    for i in range(0, len(text), 7):
        stream.feed(text[i : i + 7])
    stream.finish()
    assert "".join(parts) == text
    for part in parts:
        writer.feed(part)
    writer.end()
    shown = out.getvalue()
    assert "\n# find  it\ndef find(**kw):\n    return {\n        'a..b': kw,\n    }\n" in shown
    assert "```" not in shown and "Run it with pytest." in shown
