"""Headless counterparts of `sentinel cases import`, `sentinel qa runfile`, `/import` and
`/runfile` (ADR-019): a person's own test cases, run in their order."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.history.case_import import read_cases
from sentinel.history.cases import CaseStatus, Priority
from sentinel.llm import FakeLLM
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.services import ProjectService
from tests.headless.test_qa import SITE, _execute, _qa  # type: ignore[attr-defined]


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("shop", url=SITE)
    return tmp_path


def _plain_workbook(path: Path) -> Path:
    """A team's own sheet: a title, a blank line, their headings, merged-style scenarios."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Login tests"
    ws.append(["Shop regression pack"])
    ws.append([])
    ws.append(["Test Case ID", "Module", "Test Case Description", "Test Steps",
               "Expected Result", "Priority", "Status"])  # fmt: skip
    ws.append(["LG-1", "Home", "Home page opens", f"1. Open {SITE}/\n2. Look at the heading",
               "Page loads with HTTP 200", "P1", ""])  # fmt: skip
    ws.append(["LG-2", None, "Cart opens", f"1. Open {SITE}/cart", "Page loads", "Low", ""])
    ws.append([None, None, None, None, None, None, None])
    wb.save(path)
    return path


def test_reads_excel_csv_and_word_whatever_the_headings(tmp_path: Path) -> None:
    got = read_cases(_plain_workbook(tmp_path / "pack.xlsx"))
    assert [c.title for c in got.cases] == ["Home page opens", "Cart opens"]
    first, second = got.cases
    assert first.steps == [f"Open {SITE}/", "Look at the heading"]
    assert first.priority is Priority.HIGH and second.priority is Priority.LOW
    assert second.scenario == "Home"  # an empty (merged) cell takes the one above
    assert first.ref["tc"] == "LG-1" and first.ref["where"] == "Login tests"
    assert got.scenarios == ["Home"]

    with (tmp_path / "cases.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["TC", "Scenario", "Title", "Steps", "Expected"])
        w.writerow(["1", "Search", "Search a mug", "1. Type mug 2. Press Enter", "Mugs listed"])
    from_csv = read_cases(tmp_path / "cases.csv").cases[0]
    assert from_csv.steps == ["Type mug", "Press Enter"] and from_csv.scenario == "Search"

    doc = Document()
    doc.add_paragraph("Test plan")
    table = doc.add_table(rows=2, cols=4)
    for i, h in enumerate(["TC ID", "Test Scenario", "Steps", "Expected Result"]):
        table.rows[0].cells[i].text = h
    for i, v in enumerate(["W-1", "Checkout", "Open the cart\nPress Pay", "Order placed"]):
        table.rows[1].cells[i].text = v
    doc.save(str(tmp_path / "plan.docx"))
    from_word = read_cases(tmp_path / "plan.docx").cases[0]
    assert from_word.title == "Open the cart" and from_word.steps == ["Open the cart", "Press Pay"]

    with pytest.raises(NotFoundError):
        read_cases(tmp_path / "missing.xlsx")
    (tmp_path / "old.xls").write_bytes(b"x")
    with pytest.raises(ConfigError, match=r"save it as \.xlsx"):
        read_cases(tmp_path / "old.xls")
    (tmp_path / "empty.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="No test cases found"):
        read_cases(tmp_path / "empty.csv")


def test_import_run_in_order_and_write_results_into_a_copy(shop: Path) -> None:
    pack = _plain_workbook(shop / "pack.xlsx")
    llm = FakeLLM(
        [  # type: ignore[list-item]
            *_execute(SITE + "/", "passed", "Shop heading shown", False),
            *_execute(SITE + "/cart", "failed", 'Page says "cart service down"', True),
        ]
    )
    qa = _qa(shop, llm)
    got = qa.import_cases("shop", f'"{pack}"')  # pasted with quotes, as Windows does
    assert [c.title for c in got.cases] == ["Home page opens", "Cart opens"]
    assert all(c.status is CaseStatus.APPROVED for c in got.cases)
    assert qa.imported_file("shop") == str(pack)

    result = qa.run_file("shop", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink())
    assert [v.case.title for v in result.run.runs] == ["Home page opens", "Cart opens"]
    out = Path(result.results)
    assert out.name == "pack - Sentinel results.xlsx" and out.parent == pack.parent
    ws = load_workbook(out)["Login tests"]
    assert ws["G3"].value == "Status"  # their own Status column is filled in
    assert [ws["G4"].value, ws["G5"].value] == ["Pass", "Fail"]
    assert ws["H3"].value == "Actual Result" and "cart service down" in ws["H5"].value
    assert ws["I3"].value == "Executed On" and len(ws["I4"].value) == 10
    assert load_workbook(pack)["Login tests"]["G4"].value is None  # the original is untouched

    again = qa.import_cases("shop", pack)  # importing again replaces the earlier copy
    assert again.replaced == 2
    assert len([c for c in qa.cases("shop") if c.status is CaseStatus.RETIRED]) == 2
    ref = json.loads(again.cases[0].ref)
    assert ref["tc"] == "LG-1" and ref["row"] == 3


def test_sentinel_workbook_round_trip_and_chat(shop: Path) -> None:
    """Cases exported to Sentinel's own workbook come back in the same order."""
    from tests.headless.test_chat import _chat, _Yes  # type: ignore[attr-defined]

    qa = _qa(shop, FakeLLM([]))
    store_cases = [("Login", "Good password"), ("Login", "Wrong password"), ("Cart", "Add")]
    from sentinel.history.cases import CaseStore
    from sentinel.workspace import ProjectStore

    project = ProjectStore(shop).open("shop")
    for scenario, title in store_cases:
        CaseStore(project.db).add(title=title, area="shop", priority=Priority.HIGH,
                                  steps=["a", "b"], expected="ok", scenario=scenario)  # fmt: skip
    project.close()
    exported = Path(qa.export_cases("shop", "excel"))
    got = read_cases(exported)  # the results by module are not read as more cases
    assert [(c.scenario, c.title) for c in got.cases] == store_cases
    assert got.cases[0].steps == ["a", "b"]

    chat = _chat(shop, FakeLLM([]))
    session = chat.start("shop")
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )
    reply = say(f'please run my cases in "{exported}"')  # dragged in: a quoted path
    assert reply.text.startswith("Read 3 test cases in 2 scenarios")
    assert "Senior QA review before running" in reply.text  # read first, never run blindly
    assert "only positive cases" in reply.text and not reply.ran
    assert reply.next_command == "/runfile asis"


def test_results_go_into_copies_of_csv_and_word_files(tmp_path: Path) -> None:
    from sentinel.history.case_import import write_results
    from sentinel.history.cases import CaseRun, RunStatus, TestCase

    def stored(i: int, c: object) -> TestCase:
        from sentinel.history.case_import import ImportedCase

        assert isinstance(c, ImportedCase)
        return TestCase(
            id=f"TC-{i:02d}", seq=i, title=c.title, area=c.area, priority=c.priority,
            steps=c.steps, expected=c.expected, status=CaseStatus.APPROVED,
            ref=json.dumps(c.ref), created_at="2026-12-16T10:00:00", updated_at="x",
        )  # fmt: skip

    def run(case_id: str, status: RunStatus) -> CaseRun:
        return CaseRun(
            id="r", batch="b", case_id=case_id, task_id="t", status=status, actual="seen",
            evidence_ids=[], created_at="2026-12-16T10:00:00",
        )  # fmt: skip

    path = tmp_path / "cases.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["TC", "Title", "Steps", "Expected", "Result"])
        w.writerow(["1", "Search", "Type mug", "Mugs listed", ""])
        w.writerow(["2", "Sort", "Sort by price", "Sorted", ""])
    cases = [stored(i, c) for i, c in enumerate(read_cases(path).cases, 1)]
    out = write_results(path, cases, {"TC-01": run("TC-01", RunStatus.PASSED)})
    with out.open(encoding="utf-8-sig", newline="") as f:
        table = list(csv.reader(f))
    assert table[0] == ["TC", "Title", "Steps", "Expected", "Result", "Actual Result",
                        "Executed On"]  # fmt: skip
    assert table[1][4:] == ["Pass", "seen", "2026-12-16"] and table[2][4] == ""

    doc = Document()
    table_ = doc.add_table(rows=2, cols=3)
    for i, h in enumerate(["Title", "Steps", "Expected"]):
        table_.rows[0].cells[i].text = h
    for i, v in enumerate(["Checkout", "Press Pay", "Order placed"]):
        table_.rows[1].cells[i].text = v
    doc.save(str(tmp_path / "plan.docx"))
    cases = [stored(1, read_cases(tmp_path / "plan.docx").cases[0])]
    out = write_results(tmp_path / "plan.docx", cases, {"TC-01": run("TC-01", RunStatus.FAILED)})
    result = Document(str(out))
    assert any(p.text == "Sentinel results" for p in result.paragraphs)
    assert [c.text for c in result.tables[-1].rows[1].cells] == [
        "Checkout", "Fail", "seen", "2026-12-16"
    ]  # fmt: skip
    with pytest.raises(NotFoundError, match="has run yet"):
        write_results(tmp_path / "plan.docx", cases, {})


def test_review_finds_weak_spots_and_the_model_suggests_fixes(shop: Path) -> None:
    from sentinel.analysis.case_review import lint_cases, parse_review
    from sentinel.history.cases import TestCase

    def case(cid: str, title: str, steps: list[str], expected: str, scenario: str) -> TestCase:
        return TestCase(
            id=cid, seq=int(cid[3:]), title=title, area=scenario, scenario=scenario,
            priority=Priority.HIGH, steps=steps, expected=expected,
            status=CaseStatus.APPROVED, created_at="x", updated_at="x",
        )  # fmt: skip

    weak = [
        case("TC-01", "Login", ["Login"], "works", "Login"),
        case("TC-02", "Login", ["Login"], "works", "Login"),
        case("TC-03", "Search", ["Open the shop", "Type in the search box", "Press Enter"],
             "Matching products are listed", "Search"),
        case("TC-04", "Search empty", ["Open the shop", "Verify it works"],
             "An error 'Type something' is shown", "Search"),
    ]  # fmt: skip
    kinds = {(i.case_id, i.kind) for i in lint_cases(weak)}
    assert ("TC-01", "vague-steps") in kinds and ("TC-01", "vague-expected") in kinds
    assert ("TC-02", "duplicate") in kinds and ("TC-03", "no-data") in kinds
    assert ("TC-04", "vague-steps") in kinds
    assert ("", "no-negative") in kinds  # Login has no negative case; Search has one
    assert not any(i.scenario == "Search" and i.kind == "no-negative" for i in lint_cases(weak))

    raw = json.dumps({
        "issues": [{"case_id": "tc-01", "note": "No user name given"}, {"case_id": "TC-99"}],
        "fixes": [{"case_id": "TC-01", "steps": ["Open /login", "Type demo@x.test", "Sign in"],
                   "expected": "Dashboard shows 'Welcome'", "why": "concrete"},
                  {"case_id": "TC-77", "expected": "x"}, {"case_id": "TC-02"}],
        "additions": [{"scenario": "Login", "title": "Wrong password is refused",
                       "steps": ["Open /login", "Type a wrong password"],
                       "expected": "Error 'Invalid credentials'", "priority": "high"},
                      {"title": "no scenario"}],
    })  # fmt: skip
    review = parse_review("Here you go: " + raw, weak)
    assert [i.case_id for i in review.issues] == ["TC-01"]
    assert [f.case_id for f in review.fixes] == ["TC-01"]
    assert [a.title for a in review.additions] == ["Wrong password is refused"]
    assert parse_review("no json", weak).clean and parse_review("{bad", weak).clean
    assert "Suggested new cases (1):" in review.lines()

    # Through the service and the chat: review on import, one choice, fixes applied.
    pack = _plain_workbook(shop / "pack.xlsx")
    llm = FakeLLM(
        [  # type: ignore[list-item]
            json.dumps({"additions": [{"scenario": "Home", "title": "Cart refuses bad id",
                                       "steps": [f"Open {SITE}/cart?id=x"],
                                       "expected": "Error page", "priority": "low"}],
                        "fixes": [{"case_id": "TC-02", "expected": "Cart heading shown"}]}),
            *_execute(SITE + "/", "passed", "Shop heading shown", False),
            *_execute(SITE + "/cart", "failed", "cart service down", True),
            *_execute(SITE + "/cart?id=x", "passed", "Error page", False),
        ]
    )  # fmt: skip
    from tests.headless.test_chat import _Yes  # type: ignore[attr-defined]

    qa = _qa(shop, llm)
    qa._reviewer = lambda _sink: llm  # type: ignore[attr-defined]
    got = qa.import_cases("shop", pack)
    review = qa.review_file("shop", got.file, sink=RecordingProgressSink())
    assert review.fixes[0].case_id == "TC-02" and review.additions[0].title.startswith("Cart")
    assert qa.saved_review("shop") is not None
    changed = qa.apply_review("shop")
    assert [c.title for c in changed] == ["Cart opens", "Cart refuses bad id"]
    assert qa.case("shop", "TC-02").expected == "Cart heading shown"
    assert qa.saved_review("shop") is None  # applied once
    result = qa.run_file("shop", approvals=_Yes(), sink=RecordingProgressSink())
    assert [v.case.title for v in result.run.runs] == [
        "Home page opens", "Cart opens", "Cart refuses bad id"
    ]  # fmt: skip
    ws = load_workbook(result.results)["Login tests"]
    assert [ws["G4"].value, ws["G5"].value, ws["G6"].value] == ["Pass", "Fail", None]


def test_import_without_a_path_offers_files_and_runfile_asks_how(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.headless.test_chat import _chat, _Yes  # type: ignore[attr-defined]

    downloads = shop / "me" / "Downloads"
    downloads.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: shop / "me"))
    _plain_workbook(downloads / "pack.xlsx")
    (downloads / "notes.txt").write_text("x", encoding="utf-8")
    chat = _chat(shop, FakeLLM([]))
    session = chat.start("shop")
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )
    offer = say("/import")
    assert "drag the file into this window" in offer.text and "inbox" in offer.text
    assert [o.label for o in offer.options] == ["pack.xlsx"]
    assert (shop / "projects" / "shop" / "inbox").is_dir()
    reviewed = say(offer.options[0].command)
    assert reviewed.text.startswith("Read 2 test cases")
    # Pretend the model suggested a fix: /runfile without a choice asks how, once.
    from sentinel.analysis.case_review import CaseFix, CaseReview

    qa = chat._qa  # type: ignore[attr-defined]
    path = qa._review_path("shop", qa.imported_file("shop"))  # type: ignore[attr-defined]
    path.write_text(CaseReview(fixes=[CaseFix(case_id="TC-01", expected="x")]).model_dump_json())
    ask = say("/runfile")
    assert ask.text.startswith("The review suggested changes")
    assert [o.command for o in ask.options][:2] == ["/runfile fixed", "/runfile asis"]


def _workflow_workbook(path: Path) -> Path:
    """A step-by-step workflow pack: a title, headings on row 3 in the team's own words,
    one step per row, the workflow name only on its first row (merged cells)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Workflows"
    ws.append(["Shop - simple step by step workflows"])
    ws.append([])
    ws.append(["Workflow ID", "Workflow Name", "Step #", "Step Description",
               "Expected Outcome", "Remarks"])  # fmt: skip
    ws.append(["WF-01", "Add an item to the cart", 1, "Open the shop", "Home page shows", ""])
    ws.append([None, None, 2, "Click Add on the first mug", None, "slow"])
    ws.append([None, None, 3, "Open the cart", "The mug is in the cart", None])
    ws.append(["WF-02", "Search", 1, "Type mug in Search", None, None])
    ws.append([None, None, 2, "Press Enter", "Mugs are listed", None])
    single = wb.create_sheet("Login")
    single.append(["Step", "Action"])
    single.append([1, "Open the login page"])
    single.append([2, "Sign in with the test account"])
    notes = wb.create_sheet("Read me")
    notes.append(["Run these on staging only."])
    wb.save(path)
    return path


def test_workflow_sheets_become_cases_whatever_the_headings(tmp_path: Path) -> None:
    got = read_cases(_workflow_workbook(tmp_path / "flows.xlsx"))
    assert got.how == "headings"
    assert [c.title for c in got.cases] == [
        "Add an item to the cart", "Search", "Login workflow 1",
    ]  # fmt: skip
    cart, search, login = got.cases
    assert cart.steps == [
        "Open the shop (expect: Home page shows)", "Click Add on the first mug", "Open the cart",
    ]  # fmt: skip
    assert cart.expected == "The mug is in the cart" and cart.ref["tc"] == "WF-01"
    assert cart.ref["row"] == 3 and cart.ref["header"] == 2
    assert search.steps == ["Type mug in Search", "Press Enter"]
    assert login.steps == ["Open the login page", "Sign in with the test account"]
    assert login.expected == "Each step works with no error" and login.scenario == "Login"


def test_plain_numbered_lines_and_the_model_read_what_rules_cannot(tmp_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Flows"
    for line in ["Log in", "1. Open the site", "2. Sign in", "Expected: the dashboard shows",
                 "Add a member:", "- Open Members", "- Click Add", "Done."]:  # fmt: skip
        ws.append([line])
    wb.save(tmp_path / "lines.xlsx")
    got = read_cases(tmp_path / "lines.xlsx")
    assert got.how == "list" and [c.title for c in got.cases] == ["Log in", "Add a member"]
    assert got.cases[0].steps == ["Open the site", "Sign in"]
    assert got.cases[0].expected == "the dashboard shows"

    # Headings no rule knows: the model says which column holds what.
    with (tmp_path / "odd.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Kaam", "Kadam", "Natija"])
        w.writerow(["Login", "Open the site; sign in", "Dashboard shows"])
    asked: list[str] = []

    def mapper(prompt: str) -> str:
        asked.append(prompt)
        return (
            'Sure: {"sheets": {"csv": {"header_row": 0, "columns": {"title": 0, '
            '"steps": 1, "expected": 2, "bogus": 9}}, "Other": {}}}'
        )

    odd = read_cases(tmp_path / "odd.csv", mapper)
    assert odd.how == "model" and "row 0: [0] Kaam | [1] Kadam" in asked[0]
    case = odd.cases[0]
    assert (case.title, case.steps, case.expected) == (
        "Login", ["Open the site; sign in"], "Dashboard shows",
    )  # fmt: skip
    # Nothing found: say what was seen.
    with pytest.raises(ConfigError, match=r"What I saw:\n  - csv, row 1: Kaam \| Kadam"):
        read_cases(tmp_path / "odd.csv", lambda _p: "no idea")
    with pytest.raises(ConfigError, match=r"No test cases found in odd\.csv"):
        read_cases(tmp_path / "odd.csv")


def test_parse_mapping_drops_what_does_not_fit() -> None:
    from sentinel.history.case_import import parse_mapping

    assert parse_mapping("not json", ["a"]) == {}
    assert parse_mapping("{broken", ["a"]) == {}
    assert parse_mapping('{"sheets": []}', ["a"]) == {}
    raw = (
        '{"sheets": {"a": {"header_row": 2, "columns": {"steps": 1, "title": true}}, '
        '"b": {"columns": {"expected": 1}}, "c": {"columns": []}}}'
    )
    assert parse_mapping(raw, ["a", "b", "c"]) == {"a": (2, {"steps": 1})}


def test_a_file_given_before_the_project_is_imported_after_it(shop: Path) -> None:
    from tests.headless.test_chat import _chat, _Yes  # type: ignore[attr-defined]

    pack = _workflow_workbook(shop / "flows.xlsx")
    chat = _chat(shop, FakeLLM([]))
    session = chat.start()
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )
    wait = say(f"/import {pack}")
    assert "Which site is it for?" in wait.text and session.pending_file
    done = say("/open shop")
    assert session.project == "shop" and not session.pending_file
    assert "Now your file:" in done.text and "Read 3 test cases" in done.text
    # The path first, then /import, also works.
    again = say(f'"{pack}" /import')
    assert again.text.startswith("Read 3 test cases")
