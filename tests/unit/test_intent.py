"""No click, tap or entry without intent (ADR-049)."""

from __future__ import annotations

import pytest

from sentinel.tools.intent import changed, names


@pytest.mark.parametrize(
    ("said", "actual", "same"),
    [
        ("save", ["Save"], True),
        (" Save  changes ", ["Save changes"], True),
        ('button "Save"', ["Save", 'button "Save"'], True),
        ("Monthly maintenance bill", ["Monthly maintenance bill for March 2026"], True),
        ("Sa", ["Save"], False),
        ("Delete", ["Save"], False),
        ("unnamed", [""], True),
        ("Save", [""], False),
    ],
)
def test_names(said: str, actual: list[str], same: bool) -> None:
    assert names(said, *actual) is same


@pytest.mark.parametrize(
    ("label", "words", "is_changed"),
    [
        ("Edit", ["Delete", ""], True),
        ("Edit", ["Edit"], False),
        ("Inbox (3)", ["Inbox (4)"], False),  # a counter ticked
        ("Edit record", ["E", "Edit record"], False),  # named by its aria-label
        ("trash icon", ["", "bi-trash"], False),
        ("Edit", [], False),  # could not be read: the click reports it
    ],
)
def test_changed(label: str, words: list[str], is_changed: bool) -> None:
    assert changed(label, words) is is_changed
