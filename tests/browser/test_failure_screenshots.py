"""28 Dec: passed cases had a picture in the report and failed ones were blank."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from docx import Document
from openpyxl import load_workbook

from sentinel.history.cases import CaseStatus, CaseStore, Priority, RunStatus
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.reporting.findings import FindingStore
from sentinel.reporting.qa_docs import SHOT_SHEET
from sentinel.services import build_services
from sentinel.workspace.profiles import ProjectStore


def test_failed_steps_and_cases_have_a_picture(tmp_path: Path, channel: str, site: str) -> None:
    home = tmp_path / "home"
    services = build_services(home, {"SENTINEL_BROWSER": channel})
    services.demo.server(port=0)
    services.projects.add_target("demo-site", name="demo", url=site, env=EnvClass.LOCAL)
    project = ProjectStore(home).open("demo-site")
    try:
        store = CaseStore(project.db)
        for title in ("Home opens", "=Search works"):
            store.add(title=title, area="x", steps=["open"], expected="ok", priority=Priority.HIGH)
        ids = [c.id for c in store.list()]
        for i in ids:
            store.set_status(i, CaseStatus.APPROVED)
    finally:
        project.close()
    look = call("browser_open", url=site + "/")
    missed = call("browser_click", element="e999", label="Search", why="search")
    llm = FakeLLM(
        [
            *("plan", look, call("case_result", status="passed", actual="Opened.")),
            call("finish", summary="ok", passed=True),
            *("plan", look, missed, call("case_result", status="failed", actual="No results.")),
            call("finish", summary="bad", passed=False),
        ]
    )
    services.tasks._llm = lambda _s: llm  # type: ignore[attr-defined]
    services.tasks._planner = None  # type: ignore[attr-defined]
    run = services.qa.run(
        "demo-site", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink(), case_ids=ids
    )
    assert [v.run.status for v in run.runs] == [RunStatus.PASSED, RunStatus.FAILED]
    assert run.report and run.excel

    # The step that failed has its own picture.
    steps = services.tasks.detail("demo-site", run.runs[1].run.task_id).steps
    click = next(s for s in steps if s.tool == "browser_click")
    assert not click.ok and len(click.evidence_ids) == 2

    # The report shows both cases, the failed one large.
    html = Path(run.report).read_text(encoding="utf-8")
    [bad] = re.findall(r'<img class="failshot" src="([^"]+)"', html)
    assert (Path(run.report).parent / bad).read_bytes().startswith(b"\x89PNG")
    assert len(re.findall(r'<img class="thumb"', html)) == 1

    assert f'href="{Path(run.excel).name}"' in html  # the link opens the file next to it

    # Excel: a sheet with the failed case only, picture inside the file.
    sheet = load_workbook(run.excel)[SHOT_SHEET]
    assert [sheet["C2"].value, sheet["D2"].value] == [ids[1], "=Search works"]
    assert sheet["D2"].data_type == "s" and sheet["A3"].value is None
    with zipfile.ZipFile(run.excel) as z:
        [name] = [n for n in z.namelist() if n.startswith("xl/media/")]
        assert z.read(name).startswith(b"\x89PNG")

    doc = Document(services.qa.export_cases("demo-site", "word"))
    assert any("Results by module" in p.text for p in doc.paragraphs) and doc.inline_shapes

    # Without a cited picture the bug's own picture, else the last screen, is used.
    project = ProjectStore(home).open("demo-site")
    try:
        project.db.execute("UPDATE case_runs SET evidence_ids = '[]'")
        assert not FindingStore(project.db).list(run.runs[1].run.task_id)
    finally:
        project.close()
    again, _excel = services.qa.report("demo-site", run.batch)
    assert 'class="failshot"' in Path(again).read_text(encoding="utf-8")
