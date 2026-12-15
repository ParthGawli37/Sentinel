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
