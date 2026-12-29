"""Results by module and page of the app (28 Dec): where a case belongs, and the sheets."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from openpyxl import load_workbook

from sentinel.evidence.store import EvidenceItem
from sentinel.history.cases import Priority, TestCase
from sentinel.reporting.places import Place, Places, grouped
from sentinel.reporting.qa_docs import (
    OVERVIEW_SHEET,
    CaseLine,
    PageCases,
    QaDocData,
    fill_excel,
    fill_word,
    templates,
)
from sentinel.workspace.knowledge import NavItem

SITE = "https://shop.example/app"


def _nav(seq: int, label: str, parent: str, path: str) -> NavItem:
    return NavItem.model_validate(
        {"id": str(seq), "seq": seq, "label": label, "parent": parent, "url": SITE + path}
    )


MENU = [
    _nav(1, "Dashboard", "", "/dashboard"),
    _nav(2, "Reports", "Expenses", "/expenses/reports"),
    _nav(3, "Taxes", "Bank & Cash", "/bank-cash/taxes"),
]


def _case(title: str = "t", scenario: str = "", steps: list[str] | None = None) -> TestCase:
    return TestCase.model_validate(
        {
            "id": "TC-01", "seq": 1, "title": title, "area": "TDS", "scenario": scenario,
            "steps": steps or [], "expected": "ok", "priority": Priority.HIGH,
            "status": "approved", "created_at": "2026-12-28", "updated_at": "2026-12-28",
        }
    )  # fmt: skip


def _shots(*paths: str) -> list[EvidenceItem]:
    return [
        EvidenceItem.model_validate(
            {
                "id": f"ev{n}", "task_id": "t", "kind": "screenshot", "tool": "x", "sha256": "x",
                "size": 1,
                "media_type": "image/png", "note": f"opened: {SITE}{p}",
                "created_at": "2026",
            }
        )
        for n, p in enumerate(paths)
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("path", "place"),
    [
        ("/expenses/reports/42?tab=tds", Place("Expenses", "Reports")),
        ("/dashboard", Place("Dashboard")),
        ("/#/bank-cash/taxes", Place("Bank & Cash", "Taxes")),  # an app routed by #
        ("/bank-cash/transfers/new", Place("Bank & Cash", "Transfers")),  # not in the menu
        ("/credit_notes/9f8e7d6c5b4a39281706", Place("Credit Notes")),  # an ID is no page
        ("/", None),
    ],
)
def test_the_place_of_an_address(path: str, place: Place | None) -> None:
    menu = [*MENU, _nav(4, "Taxes", "Bank & Cash", "/#/bank-cash/taxes")]
    assert Places(menu).of_url(SITE + path) == place


def test_a_case_belongs_to_the_page_it_was_mostly_on() -> None:
    places = Places(MENU)
    run = _shots("/login", "/dashboard", "/expenses/reports", "/expenses/reports")
    assert places.of(_case(), run) == Place("Expenses", "Reports")
    # Two pages even: the later one, the first is passed on the way.
    assert places.of(_case(), _shots("/dashboard", "/bank-cash/taxes")).page == "Taxes"


def test_a_case_that_never_reached_its_module_stays_in_it() -> None:
    case = _case(scenario="Expenses - TDS", steps=["Open Reports"])
    assert Places(MENU).of(case, _shots("/login", "/login")) == Place("Expenses", "Reports")


def test_a_case_that_has_not_run_is_placed_by_its_words() -> None:
    places = Places(MENU)
    assert places.of(_case(steps=["Go to Bank & Cash > Taxes"])) == Place("Bank & Cash", "Taxes")
    assert places.of(_case(scenario="Login - wrong password")) == Place("Login")
    assert Places([]).of(_case()) == Place("TDS")


def test_pages_of_a_module_stay_together() -> None:
    a, b, c = (
        Place("Expenses", "Reports"),
        Place("Bank & Cash", "Taxes"),
        Place("Expenses", "Bills"),
    )
    got = grouped([a, b, c, a], lambda p: p)
    assert [(m, [(g.place.name, len(g.items)) for g in pages]) for m, pages in got] == [
        ("Expenses", [("Reports", 2), ("Bills", 1)]),
        ("Bank & Cash", [("Taxes", 1)]),
    ]


def test_excel_and_word_have_a_part_for_each_module(tmp_path: Path) -> None:
    def line(n: int, status: str) -> CaseLine:
        return CaseLine(case=f"TC-0{n}", title="=1+1", status=status, expected="x", actual="y")

    long = "Bank/Cash: money in and money out of the society"
    data = QaDocData(
        fields={},
        tables={"ts": [], "tc": [], "bug": [], "mod": []},
        pages=[
            PageCases(module="Expenses", page="Reports", lines=[line(1, "Pass"), line(2, "Fail")]),
            PageCases(module="Expenses", page="Bills", lines=[line(3, "Pass")]),
            PageCases(module=long, page="", lines=[line(4, "Blocked")]),
            PageCases(module=long + "!", page="", lines=[line(5, "Pass")]),
        ],
    )
    excel, word = templates(tmp_path / "tpl")
    wb = load_workbook(fill_excel(excel, tmp_path / "a.xlsx", data))
    over = wb[OVERVIEW_SHEET]
    assert [c.value for c in over[2]] == ["Expenses", "Reports", 2, 1, 1, 0, 0]
    assert over["A2"].hyperlink.location == "'Expenses'!A3"
    first = [r[0].value for r in wb["Expenses"].iter_rows()]
    assert first == [
        "Expenses", None, "Reports (1 passed, 1 failed)", "Case", "TC-01", "TC-02",
        None, "Bills (1 passed)", "Case", "TC-03",
    ]  # fmt: skip
    assert wb["Expenses"]["B5"].data_type == "s"  # never a formula
    assert len(wb.sheetnames) == len(set(wb.sheetnames)) and len(wb.sheetnames[-1]) <= 31

    doc = Document(str(fill_word(word, tmp_path / "a.docx", data)))
    heads = [p.text for p in doc.paragraphs if p.style and str(p.style.name).startswith("Heading")]
    at = heads.index("Results by module and page")
    assert heads[at + 1 : at + 4] == [
        "Expenses",
        "Reports (1 passed, 1 failed)",
        "Bills (1 passed)",
    ]
