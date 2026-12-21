"""Sentinel's own log file (ADR-025): format, daily files, size cap, secrets."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from sentinel.core import logs
from sentinel.core.logs import DailyFileHandler, RedactingFormatter
from sentinel.core.version import commit, describe
from sentinel.history.store import readable

KEY = "nvapi-canaryKEY0123456789"


def _logger(handler: logging.Handler, name: str) -> logging.Logger:
    logger = logging.getLogger(f"sentinel.test.{name}")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    return logger


def test_format_is_time_level_module_message(tmp_path: Path) -> None:
    path = logs.setup_logging(tmp_path)
    logging.getLogger("sentinel.services.auto").info('Feature "Approvals": design done')
    line = path.read_text(encoding="utf-8").splitlines()[-1]
    assert line[4] == "-" and line[10] == " " and line[13] == ":"  # 2026-12-17 17:45:02
    assert line[20:].startswith('INFO  sentinel.services.auto  Feature "Approvals"')
    assert path == tmp_path / "logs" / "sentinel.log"


def test_debug_lines_only_when_switched_on(tmp_path: Path) -> None:
    path = logs.setup_logging(tmp_path)
    log = logging.getLogger("sentinel.x")
    log.debug("hidden detail")
    logs.set_debug(True)
    assert logs.debug_on()
    log.debug("visible detail")
    text = path.read_text(encoding="utf-8")
    assert "hidden detail" not in text and "visible detail" in text
    assert logs.setup_logging(tmp_path) == path  # calling again keeps one handler
    assert not logs.debug_on()
    handlers = logging.getLogger("sentinel").handlers
    assert sum(isinstance(h, DailyFileHandler) for h in handlers) == 1


def test_secrets_are_masked_in_messages_and_tracebacks(tmp_path: Path) -> None:
    path = logs.setup_logging(tmp_path)
    logs.add_secrets(["Hunter2-site-pass"])
    log = logging.getLogger("sentinel.y")
    log.info("key %s and password Hunter2-site-pass", KEY)
    try:
        raise RuntimeError(f"bad key {KEY}")
    except RuntimeError:
        log.exception("it broke")
    text = path.read_text(encoding="utf-8")
    assert KEY not in text and "Hunter2-site-pass" not in text
    assert text.count("[REDACTED]") >= 3 and "Traceback" in text


def test_a_new_day_starts_a_new_file_and_old_days_are_kept_by_date(tmp_path: Path) -> None:
    today = [date(2026, 12, 16)]
    handler = DailyFileHandler(tmp_path, today=lambda: today[0])
    handler.setFormatter(RedactingFormatter())
    log = _logger(handler, "days")
    log.info("day one")
    today[0] = date(2026, 12, 17)
    log.info("day two")
    handler.close()
    assert "day two" in (tmp_path / "sentinel.log").read_text(encoding="utf-8")
    old = tmp_path / "sentinel-2026-12-16.log"
    assert "day one" in old.read_text(encoding="utf-8")


def test_a_full_file_rolls_over_and_only_the_newest_files_are_kept(tmp_path: Path) -> None:
    handler = DailyFileHandler(tmp_path, max_bytes=200, keep=3, today=lambda: date(2026, 12, 17))
    log = _logger(handler, "size")
    for i in range(40):
        log.info("line %02d %s", i, "x" * 60)
    handler.close()
    rotated = sorted(p.name for p in tmp_path.glob("sentinel-*.log"))
    assert len(rotated) == 3  # the rest were deleted
    assert all(p.stat().st_size < 400 for p in tmp_path.glob("*.log"))
    assert "line 39" in (tmp_path / "sentinel.log").read_text(encoding="utf-8")


def test_yesterdays_file_is_moved_aside_on_the_first_line_today(tmp_path: Path) -> None:
    (tmp_path / "sentinel.log").write_text("2026-12-16 23:59:00 INFO  sentinel  late\n")
    handler = DailyFileHandler(tmp_path, today=lambda: date(2026, 12, 17))
    _logger(handler, "yesterday").info("early")
    handler.close()
    assert "late" in (tmp_path / "sentinel-2026-12-16.log").read_text()
    assert "late" not in (tmp_path / "sentinel.log").read_text()


def test_tail(tmp_path: Path) -> None:
    path = tmp_path / "a.log"
    assert logs.tail(path) == []
    path.write_text("\n".join(str(i) for i in range(100)))
    assert logs.tail(path, 3) == ["97", "98", "99"]


def test_version_reads_the_checkout_commit(tmp_path: Path) -> None:
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    (git / "refs" / "heads" / "main").write_text("1a2b3c4d5e6f7a8b\n")
    assert commit(tmp_path / "src") == "1a2b3c4d5"
    (git / "refs" / "heads" / "main").unlink()
    (git / "packed-refs").write_text("# pack\nabcdef1234567 refs/heads/main\n")
    assert commit(tmp_path) == "abcdef123"
    (git / "HEAD").write_text("fedcba987654321\n")  # detached
    assert commit(tmp_path) == "fedcba987"
    assert commit(Path("/")) is None or isinstance(commit(Path("/")), str)
    assert describe().startswith("0.")


def test_readable_task_log_lines() -> None:
    at = "2026-12-17T12:00:00+00:00"
    step = {
        "seq": 3, "tool": "browser_click", "arguments": '{"element": "e26"}', "ok": True,
        "decision": "allow", "observation": "Done: clicked Roles\nmore", "evidence_ids": ["ev_1"],
    }  # fmt: skip
    line = readable(at, "step.finished", step)
    assert "step 3  browser_click" in line and "-> ok [allow]: Done: clicked Roles" in line
    assert "(evidence: ev_1)" in line and "more" not in line
    assert readable(at, "task.created", {"instruction": "Explore"}).endswith("run created: Explore")
    assert readable(at, "task.status", {"from": "planning", "to": "executing"}).endswith(
        "status planning -> executing"
    )
    assert readable(at, "task.plan", {"message": "1. Open"}).endswith("task.plan: 1. Open")
    assert readable("not a time", "x", {}).startswith("not a time")
