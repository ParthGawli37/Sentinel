"""Answers are laid out in parts, whatever the model sends (ADR-055)."""

import io

import pytest
from rich.console import Console

from sentinel.core.plain import speakable
from sentinel.interfaces.cli.writer import AnswerWriter

BLOCK = (
    "This is a shop for garden tools with a cart, orders, returns and a customer account area. "
    "The menu on the left goes to Dashboard, Orders, Products, Customers, Returns and Reports. "
    "The dashboard shows the sales of the day and a filter for the dates you want to see. "
    "Roles: your login is an admin, and I have no login for a customer. "
    "Bugs: 3 open, and the cart total is the worst one of them so far. "
    "What would you like to look at first?"
)
PARTS = (
    "It is a shop.\n\n## What it has\n- Orders: every order.\n- Returns\n\n"
    "How people use it:\n1. Log in.\n2. Pick a product.\n\nShall I learn the menu?"
)


def _written(text: str, size: int = 7, columns: int = 80) -> str:
    out = io.StringIO()
    writer = AnswerWriter(Console(file=out, width=columns), 11)
    for i in range(0, len(text), size):
        writer.feed(text[i : i + size])
    writer.end()
    return out.getvalue()


def test_one_long_block_becomes_parts() -> None:
    parts = _written(BLOCK).strip().split("\n\n")
    assert [p.split()[0] for p in parts] == ["This", "The", "Roles:", "Bugs:", "What"]


def test_headings_bullets_and_steps() -> None:
    assert _written(PARTS) == (
        "It is a shop.\n\n  What it has\n  - Orders: every order.\n  - Returns\n\n"
        "  How people use it\n  1. Log in.\n  2. Pick a product.\n\n  Shall I learn the menu?\n"
    )


@pytest.mark.parametrize("text", [BLOCK, "Not quite. e.g. 10:30 is late: so what?", "**No.** a"])
@pytest.mark.parametrize("size", [1, 7, 5000])
def test_no_word_is_lost_and_lines_fit(text: str, size: int) -> None:
    got = _written(text, size, 50)
    assert got.split() == text.replace("**", "").split()
    assert all(len(line) < 50 for line in got.splitlines()[1:])


def test_a_short_answer_stays_one_line() -> None:
    assert _written("Not quite. Which one worries you?") == "Not quite. Which one worries you?\n"


def test_a_heading_is_still_marked_when_read_aloud() -> None:
    assert speakable("## Roles\n- Admin") == "Roles:\n- Admin"
