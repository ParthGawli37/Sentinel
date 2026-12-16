"""Headless counterparts of `sentinel suite ...` and `/suite` (ADR-020)."""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import load_workbook

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.history.cases import CaseStatus, CaseStore, Priority
from sentinel.history.suites import SuiteStore
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.ports import RecordingProgressSink
from sentinel.workspace import ProjectStore
from sentinel.workspace.knowledge import KnowledgeStore, NavItem, Workflow
from tests.headless.test_qa import SITE, _qa, _Yes, shop  # noqa: F401  (fixture)


def _seed(home: Path) -> None:
    """Cases written out of order; the navigation says Home, then Cart, then Orders."""
    project = ProjectStore(home).open("shop")
    try:
        cases = CaseStore(project.db)
        for area, scenario, title, path in (
            ("Orders", "List orders", "Orders open", "/orders"),
            ("Cart", "Add to cart", "Cart opens", "/cart"),
            ("Home", "Landing", "Home loads", "/"),
            ("Cart", "Empty cart", "Empty cart message", "/cart"),
            ("Cart", "Add to cart", "Cart badge", "/"),
        ):
            cases.add(title=title, area=area, scenario=scenario, priority=Priority.HIGH,
                      steps=[f"Open {SITE}{path}"], expected="HTTP 200",
                      status=CaseStatus.APPROVED)  # fmt: skip
        cases.add(title="Draft", area="Cart", priority=Priority.LOW, steps=["x"], expected="y")
        knowledge = KnowledgeStore(project.db)
        knowledge.save_navigation([NavItem(label=x) for x in ("Home", "Cart", "Orders")])
        for module in ("Orders", "Cart", "Home"):
            knowledge.save_workflow(Workflow(module=module))
    finally:
        project.close()


def _result(status: str) -> list[object]:
    return [
        "plan",
        call("http_get", url=SITE + "/"),
        call("case_result", status=status, actual=status, evidence_ids=[]),
        call("finish", summary=status, passed=status == "passed"),
    ]


def test_suite_is_locked_ordered_and_runs_whole_or_in_part(shop: Path) -> None:  # noqa: F811
    _seed(shop)
    llm = FakeLLM([*_result("passed"), *_result("failed"), *_result("passed")])  # type: ignore[list-item]
    qa = _qa(shop, llm)
    suite = qa.save_suite("shop", '"Release 1.4"')
    # Navigation order (Home, Cart, Orders), then scenario as first seen, then case number.
    assert [(c.area, c.title) for c in suite.cases] == [
        ("Home", "Home loads"),
        ("Cart", "Cart opens"),
        ("Cart", "Cart badge"),
        ("Cart", "Empty cart message"),
        ("Orders", "Orders open"),
    ]
    assert suite.modules() == ["Home", "Cart", "Orders"]
    with pytest.raises(ConfigError, match="already exists"):
        qa.save_suite("shop", "release 1.4")
    with pytest.raises(ConfigError, match="name"):
        qa.save_suite("shop", "  ")

    qa.edit("shop", "TC-02", title="Cart page opens (edited)")  # later edits...
    locked, scope = qa.suite("shop", "Release 1.4 cart")
    assert scope == "cart" and "Cart opens" in [c.title for c in locked.cases]  # ...do not leak
    assert [c.id for c in locked.select("Cart")] == ["TC-02", "TC-05", "TC-04"]
    assert [c.id for c in locked.select("TC-01, tc-03")] == ["TC-03", "TC-01"]
    with pytest.raises(NotFoundError, match="Modules: Home, Cart, Orders"):
        locked.select("Billing")
    with pytest.raises(NotFoundError, match="TC-09"):
        locked.select("TC-09")
    with pytest.raises(NotFoundError, match=r"Suites: Release 1\.4"):
        qa.suite("shop", '"Nope"')

    sink = RecordingProgressSink()
    run = qa.run_suite("shop", '"Release 1.4" Cart', approvals=_Yes(), sink=sink)
    assert run.suite == "Release 1.4" and run.scope == "Cart"
    assert [v.case.id for v in run.run.runs] == ["TC-02", "TC-05", "TC-04"]
    assert [v.run.status.value for v in run.run.runs] == ["passed", "failed", "passed"]
    assert any(e.kind == "qa.suite" and "3 case(s) in order (Cart)" in e.message
               for e in sink.events)  # fmt: skip

    views = qa.suites("shop")
    assert len(views) == 1 and views[0].runs == 1
    assert (views[0].last_passed, views[0].last_total, views[0].last_scope) == (2, 3, "Cart")
    excel = qa.export_suite("shop", "Release 1.4 excel")
    assert excel.endswith("shop-suite-Release-1.4.xlsx")
    sheets = load_workbook(excel).sheetnames
    assert any("Case" in name for name in sheets)
    assert qa.export_suite("shop", '"Release 1.4" word').endswith(".docx")
    with pytest.raises(ConfigError):
        qa.export_suite("shop", '"Release 1.4" pdf')


def test_suite_store_names_and_runs(tmp_path: Path) -> None:
    from sentinel.storage.db import Database

    store = SuiteStore(Database(tmp_path / "p.db"))
    with pytest.raises(NotFoundError, match="No approved"):
        store.save("Empty", [])
    with pytest.raises(NotFoundError, match="none yet"):
        store.split("Anything")
    cases = CaseStore(Database(tmp_path / "c.db"))
    case = cases.add(title="A", area="M", priority=Priority.LOW, steps=["s"], expected="e")
    store.save("Smoke", [case])
    store.save("Smoke 2", [case])
    assert store.split("smoke 2 TC-01")[0].name == "Smoke 2"
    assert store.split("Smoke")[0].name == "Smoke"
    assert store.split("")[0].name == "Smoke 2"  # no name: the newest
    store.add_run("qa_1", "Smoke", "")
    assert [r.batch for r in store.runs("smoke")] == ["qa_1"] and store.runs("Smoke 2") == []
    store.delete("Smoke")
    assert [s.name for s in store.list()] == ["Smoke 2"]
