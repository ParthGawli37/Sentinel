"""End-to-end: a scripted model drives a real browser against the demo site."""

from pathlib import Path

from sentinel.llm import FakeLLM, LLMClient
from sentinel.llm.fake import call
from sentinel.ports import HeadlessApprovalPort, ProgressSink, RecordingProgressSink
from sentinel.reporting import Verification
from sentinel.services import build_services


def test_web_task_records_finding_report_and_knowledge(
    tmp_path: Path, site: str, channel: str
) -> None:
    services = build_services(tmp_path, {"SENTINEL_BROWSER": channel})
    services.demo.server(port=0)  # creates the project; point it at our running site
    services.projects.add_target("demo-site", name="demo", url=site, env=_local())

    llm = FakeLLM(
        [
            "1. Open pricing\n2. Record what is wrong",
            call("browser_open", url=site + "/pricing.html"),
            call(
                "record_finding",
                title="Pricing page is missing",
                severity="high",
                description="The Pricing link in the header returns 404.",
                expected="A pricing page",
                actual="HTTP 404",
                evidence_ids=[],
            ),
            call("remember", text="Header links: Home, Products, Pricing, About, Log in."),
            call("finish", summary="Pricing link is broken.", passed=False),
        ]
    )

    def factory(_s: ProgressSink) -> LLMClient:
        return llm

    services.tasks._llm = factory  # type: ignore[attr-defined]
    services.tasks._planner = factory  # type: ignore[attr-defined]
    result = services.tasks.run(
        "demo-site",
        "Check the pricing page",
        approvals=HeadlessApprovalPort(),
        sink=RecordingProgressSink(),
    )
    assert result.passed is False and result.findings == 1
    assert result.report and Path(result.report).exists()

    html = Path(result.report).read_text(encoding="utf-8")
    assert "Pricing page is missing" in html and "evidence/ev_" in html
    shots = list((Path(result.report).parent / "evidence").glob("*.png"))
    assert len(shots) >= 2

    finding = services.findings.list("demo-site")[0]
    assert finding.status is Verification.UNVERIFIED and finding.evidence_ids
    verified = services.findings.set_status("demo-site", finding.id, Verification.VERIFIED)
    assert verified.status is Verification.VERIFIED

    knowledge = services.knowledge.show("demo-site")
    assert any(p.url.endswith("/pricing.html") for p in knowledge.pages)
    assert knowledge.notes[0].source == "agent"

    files = services.reports.build("demo-site", result.task_id, pdf=True)
    assert files.pdf and Path(files.pdf).read_bytes().startswith(b"%PDF")


def _local():  # type: ignore[no-untyped-def]
    from sentinel.policy import EnvClass

    return EnvClass.LOCAL


def test_saved_login_is_typed_without_the_model_seeing_it(
    tmp_path: Path, site: str, channel: str
) -> None:
    from sentinel.adapters.browser import BrowserSession
    from sentinel.workspace.keys import MemoryKeyStore

    password = "demo123"  # noqa: S105 - the demo site's built-in test account, not a real secret
    probe = BrowserSession(channel=channel)
    try:
        page = probe.goto(site + "/login.html")
    finally:
        probe.close()
    email = next(e.id for e in page.elements if e.label == "Email")
    secret = next(e.id for e in page.elements if e.label == "Password")
    submit = next(e.id for e in page.elements if e.type == "submit")

    services = build_services(tmp_path, {"SENTINEL_BROWSER": channel}, keys=MemoryKeyStore())
    services.demo.server(port=0)
    services.projects.add_target("demo-site", name="demo", url=site, env=_local())
    llm = FakeLLM([])

    def factory(_s: ProgressSink) -> LLMClient:
        return llm

    services.tasks._llm = factory  # type: ignore[attr-defined]
    services.tasks._planner = factory  # type: ignore[attr-defined]
    services.chat.save_login("demo-site", "demo@example.com", password)
    assert services.chat.has_login("demo-site")
    llm._replies.extend(  # type: ignore[attr-defined]
        [
            "1. Log in",
            call("browser_open", url=site + "/login.html"),
            call(
                "browser_login",
                username_element=email,
                password_element=secret,
                submit_element=submit,
            ),
            call("browser_read"),
            call("finish", summary="Logged in.", passed=True),
        ]
    )
    sink = RecordingProgressSink()
    result = services.tasks.run(
        "demo-site", "Log in", approvals=HeadlessApprovalPort(), sink=sink, grants=[]
    )
    text = "\n".join(e.message for e in sink.events)
    assert "Login: typed the saved user" in text and "/account.html" in text
    steps = services.tasks.detail("demo-site", result.task_id).steps
    assert next(s for s in steps if s.tool == "browser_login").ok  # signed in = ok
    again = services.tasks.replay(  # a re-check signs in the same way first (ADR-061)
        "demo-site", result.task_id, approvals=HeadlessApprovalPort(), sink=sink
    )
    assert again.completed and "Replayed 3" in again.summary, again.summary
    assert password not in text
    assert not any(password in (m.content or "") for r in llm.requests for m in r)
    assert result.report
    for f in Path(result.report).parent.rglob("*"):
        if f.is_file() and f.suffix in (".json", ".html", ".txt", ".log"):
            assert password not in f.read_text(encoding="utf-8", errors="ignore"), f
    assert services.chat.forget_login("demo-site") and not services.chat.has_login("demo-site")


def test_role_login_picks_the_role_in_the_login_form(
    tmp_path: Path, channel: str, site: str
) -> None:
    """ADR-033: a role login picks its role in the form's dropdown before signing in."""
    from sentinel.adapters.browser import BrowserSession
    from sentinel.workspace.keys import MemoryKeyStore

    probe = BrowserSession(channel=channel)
    try:
        page = probe.goto(site + "/login.html")
    finally:
        probe.close()
    email = next(e.id for e in page.elements if e.label == "Email")
    secret = next(e.id for e in page.elements if e.label == "Password")
    role = next(e.id for e in page.elements if e.tag == "select")
    submit = next(e.id for e in page.elements if e.type == "submit")
    services = build_services(tmp_path, {"SENTINEL_BROWSER": channel}, keys=MemoryKeyStore())
    services.demo.server(port=0)
    services.projects.add_target("demo-site", name="demo", url=site, env=_local())
    llm = FakeLLM(
        [
            "1. Log in as the manager",
            call("browser_open", url=site + "/login.html"),
            call(
                "browser_login",
                username_element=email,
                password_element=secret,
                submit_element=submit,
                role_element=role,
            ),
            call("finish", summary="Logged in.", passed=True),
        ]
    )
    services.tasks._llm = lambda _s: llm  # type: ignore[attr-defined]
    services.tasks._planner = None  # type: ignore[attr-defined]
    password = "demo123"  # noqa: S105 - the demo site's built-in test account
    services.chat.save_login("demo-site", "demo@example.com", password, "Manager", "Shop manager")
    sink = RecordingProgressSink()
    result = services.tasks.run(
        "demo-site", "Log in", approvals=HeadlessApprovalPort(), sink=sink, role="Manager"
    )
    text = "\n".join(e.message for e in sink.events)
    assert 'picked the role "Shop manager"' in text
    assert "account.html?as=Shop%20manager" in text
    assert services.tasks.list("demo-site")[0].instruction.startswith("[as Manager] ")
    assert result.steps and password not in text
