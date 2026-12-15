"""Headless counterparts of report, findings, knowledge and demo-site commands."""

from pathlib import Path

import httpx2
import pytest

from sentinel.core.errors import NotFoundError
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.reporting import FindingStore, Severity, Verification
from sentinel.runtime.demo_server import DemoServer
from sentinel.services import ProjectService, build_services
from sentinel.workspace import ProjectStore
from tests.conftest import MakeTasks


def _task_with_finding(make_tasks: MakeTasks, home: Path) -> str:
    llm = FakeLLM(
        [
            "plan",
            call("http_get", url="https://demo.test/broken"),
            call("finish", summary="s", passed=False),
        ]
    )
    result = make_tasks(llm).run(
        "demo", "check", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    project = ProjectStore(home).open("demo")
    FindingStore(project.db).add(
        task_id=result.task_id,
        title="Broken page",
        severity=Severity.HIGH,
        description="500 error",
        expected="200",
        actual="500",
        url="https://demo.test/broken",
        evidence_ids=["ev_missing"],
    )
    project.close()
    return result.task_id


def test_report_from_records(make_tasks: MakeTasks, home: Path) -> None:
    task_id = _task_with_finding(make_tasks, home)
    services = build_services(home, {})
    files = services.reports.build("demo", task_id)
    html = Path(files.html).read_text(encoding="utf-8")
    assert "Broken page" in html and "ev_missing (missing)" in html
    assert "Issues found" in html and files.pdf is None
    assert len(list((Path(files.html).parent / "evidence").iterdir())) == 3


def test_summary_across_runs(make_tasks: MakeTasks, home: Path) -> None:
    first = _task_with_finding(make_tasks, home)
    second = _task_with_finding(make_tasks, home)
    files = build_services(home, {}).reports.summary("demo")
    html = Path(files.html).read_text(encoding="utf-8")
    assert "demo: 2 runs" in html and "Broken page" in html and "2 of 2" in html
    reports = Path(files.html).parent.parent
    assert (reports / first / "index.html").exists() and (reports / second / "index.html").exists()
    assert files.pdf is None


def test_findings_triage(make_tasks: MakeTasks, home: Path) -> None:
    _task_with_finding(make_tasks, home)
    findings = build_services(home, {}).findings
    f = findings.list("demo")[0]
    assert f.status is Verification.UNVERIFIED
    assert findings.set_status("demo", f.id, Verification.REJECTED, "expected").status_note
    with pytest.raises(NotFoundError):
        findings.set_status("demo", "fd_nope", Verification.VERIFIED)


def test_knowledge_service(home: Path) -> None:
    k = build_services(home, {}).knowledge
    assert k.show("demo").notes == []
    k.add_note("demo", "Test user is qa@example.com")
    assert k.show("demo").notes[0].text == "Test user is qa@example.com"
    k.forget("demo")
    assert k.show("demo").notes == []


def test_knowledge_reaches_the_prompt(make_tasks: MakeTasks, home: Path) -> None:
    build_services(home, {}).knowledge.add_note("demo", "Use the staging admin page")
    llm = FakeLLM(["plan", call("finish", summary="s", passed=True)])
    make_tasks(llm).run("demo", "x", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink())
    assert "Use the staging admin page" in llm.requests[0][0].content


def test_demo_service_creates_and_updates_project(tmp_path: Path) -> None:
    demo = build_services(tmp_path, {}).demo
    server = demo.server(port=0)
    server.stop()
    server2 = demo.server(port=0)
    profile = ProjectService(tmp_path).get("demo-site")
    assert profile.targets[0].url == server2.url
    server2.stop()


def test_demo_server_serves_site() -> None:
    server = DemoServer(port=0)
    url = server.start()
    try:
        assert "Bluebird Shop" in httpx2.get(url + "/index.html").text
        assert httpx2.get(url + "/pricing.html").status_code == 404
    finally:
        server.stop()


def test_knowledge_store_prompt_context(home: Path) -> None:
    from sentinel.workspace.knowledge import KnowledgeStore

    project = ProjectStore(home).open("demo")
    store = KnowledgeStore(project.db)
    assert "first run" in store.prompt_context()
    store.record_page(url="https://demo.test/", title="Home", task_id="t1", elements=["e1"])
    store.record_page(url="https://demo.test/", title="Home", task_id="t2", elements=["e1"])
    assert store.pages()[0].visits == 2
    assert "https://demo.test/ | Home | 2" in store.prompt_context()
    project.close()
