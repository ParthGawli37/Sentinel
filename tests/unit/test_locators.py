"""ADR-030: locators, their strength, finding an element again and healing."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from sentinel.reporting.guide import LocatorRow, SiteGuide, render_guide
from sentinel.storage.db import Database
from sentinel.workspace.locators import (
    LocatorStore,
    Strength,
    best,
    clean,
    find,
    heal_note,
    parse_used,
    strength,
    used_line,
)


def test_clean_orders_keys_and_drops_made_up_ids() -> None:
    assert list(clean({"text": "Go", "id": "go", "css": ""})) == ["id", "text"]
    for made_up in ("ember123", ":r4:", "mui-17", "a1b2c3d4e5f6", "react-select-2"):
        assert "id" not in clean({"id": made_up, "text": "x"}), made_up
    assert clean({"id": "save-btn"}) == {"id": "save-btn"}
    assert len(clean({"text": "x" * 500})["text"]) == 200


def test_strength_and_best_in_words() -> None:
    assert strength({"testid": "t"}) is Strength.STRONG
    assert strength({"role": "button:Save"}) is Strength.MEDIUM
    assert strength({"text": "Save", "xpath": "/html/body/button"}) is Strength.WEAK
    assert best({"role": "button:Save", "testid": "save"}) == "test id = save"
    assert best({}) == "(none)"


def test_find_takes_the_strongest_key_that_picks_exactly_one() -> None:
    page = [
        {"id": "a", "role": "button:Edit", "text": "Edit"},
        {"id": "b", "role": "button:Edit", "text": "Edit"},
        {"role": "button:Save", "text": "Save"},
    ]
    assert find({"id": "b", "role": "button:Edit"}, page) == (1, "id")
    # The id was renamed; role + label still picks one element.
    assert find({"id": "save-old", "role": "button:Save"}, page) == (2, "role")
    # Two elements share the label and the id is gone: never guess.
    assert find({"id": "c", "role": "button:Edit"}, page) is None
    assert find({"text": "Delete"}, page) is None


def test_heal_note_only_when_a_fallback_was_needed() -> None:
    saved = {"id": "go-btn", "role": "button:Search"}
    assert heal_note(saved, "id") == ""
    note = heal_note(saved, "role")
    assert note.startswith("Healed: id 'go-btn' no longer finds it")
    assert "role + label 'button:Search'" in note


def test_used_line_round_trips_and_bad_lines_are_ignored() -> None:
    used = {"element": {"id": "go", "text": "Go"}}
    obs = f"Clicked Go\n{used_line(used)}\nEvidence: ev_1"
    assert parse_used(obs) == used
    assert parse_used("Locators used: {not json") == {}
    assert parse_used("Locators used: [1]") == {}
    assert parse_used("nothing here") == {}


def test_store_saves_counts_heals_and_lists_weak_ones(tmp_path: Path) -> None:
    db = Database(tmp_path / "p.db")
    store = LocatorStore(db)
    store.seen("/", [('button "Go"', {"id": "go"}), ('link "Help"', {"text": "Help"})], "t1")
    store.seen("/", [("nothing", {"css": ""})], "t1")  # no locators: not saved
    store.used("/", 'link "Help"', {"text": "Help"}, "t2")
    store.used("/", 'link "Help"', {"text": "Help"}, "t3")
    store.healed("/", 'button "Go"', "Healed: id 'go' no longer finds it")
    rows = store.all()
    assert [r.name for r in rows] == ['link "Help"', 'button "Go"']
    assert rows[0].uses == 2 and rows[0].last_task == "t3"
    assert rows[1].healed.startswith("Healed") and rows[1].best == "id = go"
    assert [r.name for r in store.weak()] == ['link "Help"']
    assert store.all("/other") == []
    db.close()


def test_guide_lists_weak_locators_and_writes_the_locator_sheet(tmp_path: Path) -> None:
    weak = LocatorRow(page="/", element='link "Help"', best="text = Help", strength="weak", uses=2)
    strong = LocatorRow(page="/", element='button "Go"', best="id = go", strength="strong")
    guide = SiteGuide(
        project="demo", generated_at="2026-12-21T10:00", entries=[], locators=[weak, strong],
        weak=[weak],
    )  # fmt: skip
    html = render_guide(guide, tmp_path, {}).read_text(encoding="utf-8")
    assert "hard to find again" in html and "text = Help" in html
    book = load_workbook(tmp_path / "locators.xlsx")
    assert book.sheetnames == ["Locators", "Weak locators"]
    assert book["Locators"].max_row == 3 and book["Weak locators"]["B2"].value == 'link "Help"'
