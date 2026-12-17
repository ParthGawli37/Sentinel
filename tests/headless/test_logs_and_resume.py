"""Headless counterparts of `sentinel logs`, `/logs`, `/debug` and the start-up offer to
continue unfinished work (ADR-025)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from sentinel.core import logs
from sentinel.history.auto import AutoJobStore, JobStatus, StageStatus
from sentinel.llm.fake import call
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.runtime.processes import is_alive
from sentinel.services import LogService, ProjectService, ResumeService, build_services
from sentinel.workspace import ProjectStore
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.logins import LoginStore
from tests.conftest import MakeTasks, fake
from tests.headless.test_auto import _auto, _Qa

KEY = "nvapi-canaryKEY0123456789"
PASSWORD = "Canary-Pass-9876"  # noqa: S105 - a canary, not a real password


def test_start_writes_who_runs_and_the_update_result(tmp_path: Path) -> None:
    service = LogService(tmp_path, lambda: [KEY])
    path = service.start(update="updated 1a2b3c4 to 5d6e7f8", command="chat")
    text = path.read_text(encoding="utf-8")
    assert "Sentinel 0." in text and "started (chat)" in text
    assert "Update check: updated 1a2b3c4 to 5d6e7f8" in text
    assert f"Data folder: {tmp_path}" in text
    view = service.view()
    assert view.path == str(path) and view.lines[-1].endswith(f"Data folder: {tmp_path}")
    assert service.set_debug(True) and service.view().debug


def test_update_result_comes_from_the_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SENTINEL_UPDATE", "up to date")
    path = LogService(tmp_path).start()
    assert "Update check: up to date" in path.read_text(encoding="utf-8")


def test_no_secret_reaches_any_log(tmp_path: Path) -> None:
    """Canary: a saved API key and a saved site password never appear in sentinel.log
    or a run's logs, even when a run's text contains them."""
    ProjectService(tmp_path).create("demo", url="https://demo.test")
    keys = MemoryKeyStore()
    keys.set("nim", KEY)
    LoginStore(keys).set("demo", "qa-user", PASSWORD)
    services = build_services(tmp_path, {}, keys=keys)
    services.logs.start()
    logs.set_debug(True)
    logging.getLogger("sentinel.test").info("typed %s with key %s", PASSWORD, KEY)
    text = services.logs.path.read_text(encoding="utf-8")
    assert PASSWORD not in text and KEY not in text and "[REDACTED]" in text


def test_a_run_writes_sentinel_log_and_a_readable_run_log(
    home: Path, make_tasks: MakeTasks
) -> None:
    path = LogService(home).start(debug=True)
    llm = fake(
        "1. Open the page",
        call("http_get", url="https://demo.test/"),
        call("finish", summary="Loads. key nvapi-supersecretvalue123", passed=True),
    )
    result = make_tasks(llm).run(
        "demo", "Check the page", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    text = path.read_text(encoding="utf-8")
    assert f"Run {result.task_id} started on demo: Check the page" in text
    assert f"Run {result.task_id} ended done after 2 steps" in text
    assert "nvapi-supersecretvalue123" not in text
    run_log = home / "projects" / "demo" / "logs" / f"{result.task_id}.log"
    lines = run_log.read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith("run created: Check the page")
    assert any("step 1  http_get" in line and "-> ok [allow]" in line for line in lines)
    assert all("nvapi-supersecretvalue123" not in line for line in lines)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("shop", url="https://shop.test")
    return tmp_path


def _job(home: Path, status: JobStatus, pid: int = 0) -> str:
    project = ProjectStore(home).open("shop")
    store = AutoJobStore(project.db)
    job = store.create(["login", "cart"])
    for s in job.stages:
        if s.feature == "login":
            s.status = StageStatus.DONE
    job.status, job.pid = status, pid
    store.save(job)
    project.close()
    return job.id


def test_unfinished_autonomous_run_is_offered_and_can_be_left(shop: Path) -> None:
    job_id = _job(shop, JobStatus.STOPPED)
    resume = ResumeService(shop)
    [item] = resume.unfinished()
    assert item.project == "shop" and item.job_id == job_id and item.done == 1
    assert item.title == 'shop: autonomous run "login, cart" (1 of 2 features done, stopped)'
    assert "- login" in item.details
    resume.leave("shop", job_id)
    assert resume.unfinished() == []
    resume.leave("shop", "auto_missing")  # nothing to leave: no error


def test_a_run_another_window_drives_is_not_offered(shop: Path) -> None:
    _job(shop, JobStatus.RUNNING, pid=4242)
    assert ResumeService(shop, alive=lambda _pid: True).unfinished() == []
    [item] = ResumeService(shop, alive=lambda _pid: False).unfinished()
    assert "stopped halfway" in item.title  # the window that drove it crashed


def test_finished_runs_are_not_offered(shop: Path) -> None:
    _job(shop, JobStatus.DONE)
    assert ResumeService(shop).unfinished() == []


def test_crash_then_restart_offers_the_job_and_continue_finishes_it(shop: Path) -> None:
    """A crash leaves the job RUNNING with a dead process; Continue resumes it."""
    qa = _Qa()
    auto = _auto(shop, qa)
    job = auto.start("shop", "login", sink=RecordingProgressSink())
    assert job.status is JobStatus.DONE and job.pid > 0
    crashed = _job(shop, JobStatus.RUNNING, pid=999_999_999)  # no such process
    [item] = ResumeService(shop).unfinished()
    assert item.job_id == crashed
    resumed = auto.resume("shop", sink=RecordingProgressSink())
    assert resumed.id == crashed and resumed.status is JobStatus.DONE
    assert ResumeService(shop).unfinished() == []


def test_is_alive() -> None:
    assert is_alive(os.getpid())
    assert not is_alive(0) and not is_alive(999_999_999)


def test_cli_logs_and_debug_commands(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sentinel.interfaces.cli import app as cli

    services = build_services(home, {})
    services.logs.start()
    printed: list[str] = []
    monkeypatch.setattr(cli.console, "print", lambda *a, **_k: printed.append(str(a[0])))
    opened: list[str] = []
    monkeypatch.setattr(cli, "_open_folder", opened.append)
    assert cli._logs_command(services, "/logs")  # pyright: ignore[reportPrivateUsage]
    assert any("Data folder" in p for p in printed)
    assert cli._logs_command(services, "/debug on")  # pyright: ignore[reportPrivateUsage]
    assert logs.debug_on()
    assert cli._logs_command(services, "/logs open")  # pyright: ignore[reportPrivateUsage]
    assert opened == [str(home / "logs")]
    assert not cli._logs_command(services, "/qa login")  # pyright: ignore[reportPrivateUsage]
