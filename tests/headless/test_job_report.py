"""28 Dec: "is not in the structure you say it will be in": the report of one job, also of a
job that was stopped, by module and page."""

from __future__ import annotations

from pathlib import Path

from sentinel.evidence.store import EvidenceStore
from sentinel.history.store import HistoryStore, StepRecord, TaskStatus
from sentinel.services import build_services
from sentinel.services.reports import ReportService, step_words
from sentinel.workspace.profiles import ProjectProfile, ProjectStore

SITE = "https://shop.example/app"


def _step(seq: int, tool: str, arguments: str, ids: list[str], observation: str = "") -> StepRecord:
    return StepRecord(
        task_id="task_1", seq=seq, tool=tool, arguments=arguments, decision="allow",
        ok=not observation, observation=observation, evidence_ids=ids, created_at="2026",
    )  # fmt: skip


def test_a_stopped_job_says_what_it_checked(tmp_path: Path) -> None:
    ProjectStore(tmp_path).create(ProjectProfile(name="shop"))
    project = ProjectStore(tmp_path).open("shop")
    try:
        history = HistoryStore(project.db, project.log_dir)
        evidence = EvidenceStore(project.evidence_dir, project.db)
        history.create_task("task_1", "Check TDS in Reports. " + "Then the journal entry. " * 30)
        for seq, (tool, args, page, seen) in enumerate(
            [
                ("browser_open", '{"url": "x"}', "/expenses/reports", ""),
                ("browser_click", '{"element": "e4", "label": "TDS", "why": "open the tab"}',
                 "/expenses/reports", ""),
                ("browser_click", '{"element": "e9"}', "/bank-cash/taxes", "Error: not there"),
            ],
            1,
        ):  # fmt: skip
            e = evidence.put(task_id="task_1", kind="screenshot", media_type="image/png",
                             data=f"png{seq}".encode(), tool=tool,
                             note=f"x: {SITE}{page}")  # fmt: skip
            history.add_step(_step(seq, tool, args, [e.id], seen))
        history.update("task_1", status=TaskStatus.CANCELLED, summary="stopped by a person (Esc)")
    finally:
        project.close()

    reports = ReportService(tmp_path)
    html = Path(reports.build("shop", "task_1").html).read_text(encoding="utf-8")
    assert "<h1>Check TDS in Reports." in html and "the rest was not checked" in html
    assert "3 steps on 2 pages" in html and "Click &#34;TDS&#34;" in html
    order = [
        html.index(x) for x in (">Expenses</h2>", 'id="step-2"', ">Bank Cash</h2>", 'id="step-3"')
    ]
    assert order == sorted(order)
    assert [m.name for m in reports.modules("shop", "task_1")] == ["Expenses", "Bank Cash"]

    chat = build_services(tmp_path).chat  # the same list in the chat, under the reply
    said = chat._went_through("shop", ["task_1"])  # pyright: ignore[reportPrivateUsage]
    assert said.split("What I went through:\n")[1].splitlines() == [
        "Expenses", "  Reports: 2 steps", "Bank Cash", "  Taxes: 1 step, 1 with a problem",
    ]  # fmt: skip
    assert chat._went_through("shop", []) == ""  # pyright: ignore[reportPrivateUsage]


def test_a_step_in_plain_words_has_no_element_numbers() -> None:
    assert step_words(_step(1, "browser_click", '{"element": "e9"}', [])).what == "Click"
    assert step_words(_step(1, "browser_click", "not json", [])).what == "Click"
    failed = step_words(_step(1, "browser_click", "{}", [], "Error: not there"))
    assert failed.result == "failed: not there"
    denied = _step(1, "browser_click", "{}", []).model_copy(update={"decision": "deny"})
    assert step_words(denied).result == "not done: it was not allowed"


def test_no_green_verdict_above_steps_with_a_problem(tmp_path: Path) -> None:
    ProjectStore(tmp_path).create(ProjectProfile(name="shop"))
    project = ProjectStore(tmp_path).open("shop")
    try:
        history = HistoryStore(project.db, project.log_dir)
        for task, seen in (("task_1", "Error: not there"), ("task_2", "")):
            history.create_task(task, "Look at the pages")
            history.add_step(
                _step(1, "browser_click", "{}", [], seen).model_copy(update={"task_id": task})
            )
            history.update(task, status=TaskStatus.DONE, summary="All pages open.")
    finally:
        project.close()
    reports = ReportService(tmp_path)
    bad, good = (
        Path(reports.build("shop", t).html).read_text(encoding="utf-8")
        for t in ("task_1", "task_2")
    )
    assert "pill-warn" in bad and "1 step with a problem" in bad and "No issues found" not in bad
    assert "pill-ok" in good and "No issues found" in good
