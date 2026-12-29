from pathlib import Path

import pytest
from pydantic import BaseModel

from sentinel.adapters.api.http import HttpAdapter
from sentinel.evidence import EvidenceStore
from sentinel.policy import AuditLog, Decision, EnvClass, Permission, PolicyEngine
from sentinel.ports import HeadlessApprovalPort
from sentinel.runtime.cancellation import CancellationToken
from sentinel.storage.db import Database
from sentinel.tools import (
    ToolContext,
    ToolOutput,
    ToolPipeline,
    ToolRegistry,
    ToolSpec,
    finish_tool,
    http_get_tool,
)


class _Args(BaseModel):
    n: int


def _boom(_a: _Args, _c: ToolContext) -> ToolOutput:
    raise RuntimeError("adapter exploded")


def _big(_a: _Args, _c: ToolContext) -> ToolOutput:
    return ToolOutput(observation="x" * 10_000 + " nvapi-SECRETSECRETSECRET")


def _spec(name: str, handler: object, perm: Permission = Permission.READ) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=name,
        input_model=_Args,
        permission=perm,
        target=lambda _a: "https://demo.test/x",
        handler=handler,  # type: ignore[arg-type]
    )


def _pipeline(
    tmp_path: Path, http: HttpAdapter, env: EnvClass, approve: bool = False
) -> tuple[ToolPipeline, EvidenceStore, AuditLog, HeadlessApprovalPort]:
    db = Database(tmp_path / "p.db")
    ev, audit = EvidenceStore(tmp_path / "ev", db), AuditLog(db)
    approvals = HeadlessApprovalPort(grant=lambda _r: approve)
    reg = ToolRegistry(
        [
            http_get_tool(http),
            finish_tool(),
            _spec("boom", _boom),
            _spec("big", _big),
            _spec("exec", _big, Permission.EXECUTE),
        ]
    )
    pipe = ToolPipeline(
        registry=reg,
        policy=PolicyEngine(),
        approvals=approvals,
        evidence=ev,
        audit=audit,
        classify=lambda _t: env,
    )
    return pipe, ev, audit, approvals


CTX = ToolContext(task_id="t1", cancel=CancellationToken())


def test_allowed_call_stores_evidence_and_audit(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, ev, audit, _ = _pipeline(tmp_path, http, EnvClass.STAGING)
    obs = pipe.invoke("http_get", {"url": "https://demo.test/"}, CTX)
    assert obs.ok and obs.decision is Decision.ALLOW
    assert "HTTP 200" in obs.text and "Welcome" in obs.text
    items = ev.for_task("t1")
    assert [i.kind for i in items] == ["tool_call", "http_response"]
    assert [i.id for i in items] == obs.evidence_ids
    assert ev.read(items[1]).startswith(b"<html>")
    assert audit.entries("t1")[0]["outcome"] == "ok"


def test_http_error_and_binary(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, *_ = _pipeline(tmp_path, http, EnvClass.LOCAL)
    assert not pipe.invoke("http_get", {"url": "https://demo.test/broken"}, CTX).ok
    assert (
        "bytes of image/png"
        in pipe.invoke("http_get", {"url": "https://demo.test/logo.png"}, CTX).text
    )


def test_unknown_tool_and_bad_args(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, *_ = _pipeline(tmp_path, http, EnvClass.LOCAL)
    assert "Unknown tool" in pipe.invoke("nope", {}, CTX).text
    assert "Invalid arguments" in pipe.invoke("http_get", {"url": "not a url"}, CTX).text


def test_ask_goes_to_approval_port(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, _, audit, approvals = _pipeline(tmp_path, http, EnvClass.UNCLASSIFIED)
    obs = pipe.invoke("http_get", {"url": "https://elsewhere.test/"}, CTX)
    assert not obs.ok and obs.decision is Decision.DENY and "Denied" in obs.text
    assert approvals.requests[0].permission == "read"
    assert audit.entries("t1")[0]["outcome"] == "denied"

    pipe2, *_ = _pipeline(tmp_path / "b", http, EnvClass.UNCLASSIFIED, approve=True)
    assert pipe2.invoke("http_get", {"url": "https://elsewhere.test/"}, CTX).ok


def test_deny_without_asking_on_production_execute(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, _, _, approvals = _pipeline(tmp_path, http, EnvClass.PRODUCTION)
    assert pipe.invoke("exec", {"n": 1}, CTX).decision is Decision.DENY
    assert approvals.requests == []


def test_adapter_failure_is_recorded(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, ev, audit, _ = _pipeline(tmp_path, http, EnvClass.LOCAL)
    obs = pipe.invoke("boom", {"n": 1}, CTX)
    assert not obs.ok and "adapter exploded" in obs.text
    assert len(ev.for_task("t1")) == 1 and audit.entries("t1")[0]["outcome"] == "error"


def test_observation_truncated_and_redacted(tmp_path: Path, http: HttpAdapter) -> None:
    pipe, *_ = _pipeline(tmp_path, http, EnvClass.LOCAL)
    obs = pipe.invoke("big", {"n": 1}, CTX)
    assert "stored as evidence]" in obs.text and "SECRET" not in obs.text
    assert len(obs.text) < 8200 and "\nEvidence: ev_" in obs.text


def test_registry_rejects_duplicates(http: HttpAdapter) -> None:
    reg = ToolRegistry([finish_tool()])
    try:
        reg.register(finish_tool())
    except ValueError as exc:
        assert "already registered" in str(exc)
    assert reg.names() == ["finish"]
    assert reg.schemas()[0].parameters["properties"]["passed"]


def test_browser_login_is_offered_only_with_a_saved_login(tmp_path: Path) -> None:
    from sentinel.adapters.browser import BrowserSession
    from sentinel.adapters.browser.playwright_adapter import _navigating
    from sentinel.tools import ScreenTracker
    from sentinel.tools.browser import browser_tools
    from sentinel.workspace.knowledge import KnowledgeStore
    from sentinel.workspace.logins import SiteLogin

    session = BrowserSession()  # not started: building the tools opens no browser
    knowledge = KnowledgeStore(Database(tmp_path / "k.db"))

    def names(login: object) -> list[str]:
        specs = browser_tools(session, knowledge, ScreenTracker(), login=login)  # type: ignore[arg-type]
        return [s.name for s in specs]

    assert "browser_login" not in names(None)
    assert "browser_login" not in names(lambda: None)
    assert "browser_login" in names(lambda: SiteLogin(username="u", password="p"))  # noqa: S106
    assert _navigating(Exception("Execution context was destroyed, most likely navigation"))
    assert not _navigating(Exception("Timeout 10000ms exceeded"))


def test_tool_arguments_sent_as_one_string_are_accepted() -> None:
    from sentinel.tools.common import FindingArgs, WorkflowArgs

    f = FindingArgs.model_validate(
        {
            "title": "t",
            "severity": "high",
            "description": "d",
            "expected": "e",
            "actual": "a",
            "evidence_ids": '["ev_0bf392b41a04", ev_3fa2981182a5]',
        }
    )
    assert f.evidence_ids == ["ev_0bf392b41a04", "ev_3fa2981182a5"]
    w = WorkflowArgs.model_validate(
        {"module": "PIM", "steps": "1. Open PIM\n2. Search", "tabs": "List, Add", "fields": '["A"]'}
    )
    assert w.steps == ["Open PIM", "Search"] and w.tabs == ["List", "Add"] and w.fields == ["A"]
    assert WorkflowArgs.model_validate({"module": "X", "actions": "[broken"}).actions == ["[broken"]


def test_runs_follow_the_saved_browser_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sentinel.adapters.browser import playwright_adapter
    from sentinel.services import ProjectService, build_services
    from sentinel.workspace import ProjectStore
    from sentinel.workspace.keys import MemoryKeyStore
    from sentinel.workspace.settings import SettingsStore

    made: list[bool] = []
    real = playwright_adapter.BrowserSession.__init__

    def spy(self: object, **kw: object) -> None:
        made.append(bool(kw.get("headless", True)))
        real(self, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(playwright_adapter.BrowserSession, "__init__", spy)
    ProjectService(tmp_path).create("shop", url="https://shop.test")
    services = build_services(tmp_path, {}, keys=MemoryKeyStore())
    project = ProjectStore(tmp_path).open("shop")
    try:
        services.tasks._tools(project)  # type: ignore[attr-defined]
        services.chat.show_browser(True)
        assert SettingsStore(tmp_path).load().show_browser
        services.tasks._tools(project)  # type: ignore[attr-defined]
    finally:
        project.close()
    assert made == [True, False]  # hidden, then shown live without a restart
