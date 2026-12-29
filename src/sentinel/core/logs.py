"""Sentinel's own log file, ``<home>/logs/sentinel.log`` (ADR-025).

The standard ``logging`` module, in the format automation frameworks use::

    2026-12-17 17:45:02 INFO  sentinel.services.auto  Feature "Approvals": design done

- One file per day: at the first line of a new day (or past ``MAX_BYTES``) the current
  file becomes ``sentinel-YYYY-MM-DD.log`` (``-2``, ``-3``... for more of one day) and
  a new ``sentinel.log`` starts. The newest ``KEEP`` old files are kept.
- Every line, tracebacks included, goes through the secret redactor: API keys and saved
  passwords never reach the file (CLAUDE.md rule 8).
- Screenshots and page captures never go in; lines name their evidence IDs instead.

Everything stays on this machine. Packages log with ``logging.getLogger(__name__)``;
nothing is written until ``setup_logging`` is called (the CLI does it at start-up), so
tests and library use stay quiet.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
from collections.abc import Callable, Iterable
from datetime import date, datetime
from pathlib import Path

from sentinel.core.redact import Redactor

LOG_NAME = "sentinel.log"
MAX_BYTES = 10 * 1024 * 1024
KEEP = 14
FORMAT = "%(asctime)s %(levelname)-5s %(name)s  %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_ROTATED = re.compile(r"^sentinel-(\d{4}-\d{2}-\d{2})(?:-(\d+))?\.log$")
_ROOT = "sentinel"


class RedactingFormatter(logging.Formatter):
    """Formats a record (message and traceback), then masks secrets in the result."""

    def __init__(self) -> None:
        super().__init__(FORMAT, DATE_FORMAT)
        self._lock = threading.Lock()
        self._secrets: set[str] = set()
        self._redact = Redactor()

    def add_secrets(self, values: Iterable[str]) -> None:
        with self._lock:
            self._secrets.update(v for v in values if v)
            self._redact = Redactor(self._secrets)

    def format(self, record: logging.LogRecord) -> str:
        return self._redact(super().format(record))


class DailyFileHandler(logging.FileHandler):
    """``sentinel.log`` for today; older days (and overflow past ``max_bytes``) are
    renamed with their date and only the newest ``keep`` of those are kept.

    Another Sentinel window may hold the file open; on Windows the rename then fails and
    this window simply keeps appending to the same file until the next try."""

    def __init__(
        self,
        folder: Path,
        *,
        max_bytes: int = MAX_BYTES,
        keep: int = KEEP,
        today: Callable[[], date] = date.today,
    ) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self._max = max_bytes
        self._keep = keep
        self._today = today
        path = folder / LOG_NAME
        self._day = _file_day(path) or today()
        super().__init__(path, encoding="utf-8", delay=True)

    def emit(self, record: logging.LogRecord) -> None:
        day = self._today()
        try:
            size = Path(self.baseFilename).stat().st_size
        except OSError:
            size = 0
        if size and (day != self._day or size >= self._max):
            self._rotate()
        self._day = day
        super().emit(record)

    def _rotate(self) -> None:
        if self.stream is not None:  # pyright: ignore[reportUnnecessaryComparison]
            self.stream.close()
            self.stream = None  # pyright: ignore[reportAttributeAccessIssue]
        current = Path(self.baseFilename)
        target = self.folder / f"sentinel-{self._day.isoformat()}.log"
        n = 1
        while target.exists():
            n += 1
            target = self.folder / f"sentinel-{self._day.isoformat()}-{n}.log"
        try:
            current.rename(target)
        except OSError:
            return  # another window has it open: keep appending, try again later
        self._prune()

    def _prune(self) -> None:
        old = [p for p in self.folder.iterdir() if _ROTATED.match(p.name)]
        old.sort(key=_rotated_key, reverse=True)
        for path in old[self._keep :]:
            with contextlib.suppress(OSError):
                path.unlink()


def _rotated_key(path: Path) -> tuple[str, int]:
    m = _ROTATED.match(path.name)
    return (m.group(1), int(m.group(2) or 1)) if m else ("", 0)


def _file_day(path: Path) -> date | None:
    """The day of the first line of an existing log file (it may be from yesterday)."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
        return datetime.strptime(first[:10], "%Y-%m-%d").date()
    except (OSError, ValueError):
        return None


_formatter = RedactingFormatter()
_handler: DailyFileHandler | None = None


def setup_logging(home: Path, *, debug: bool = False) -> Path:
    """Start writing ``<home>/logs/sentinel.log``. Safe to call more than once; a later
    call can switch DEBUG lines on or off. Returns the log file's path."""
    global _handler
    logger = logging.getLogger(_ROOT)
    folder = home / "logs"
    if _handler is None or _handler.folder != folder:
        if _handler is not None:
            logger.removeHandler(_handler)
            _handler.close()
        _handler = DailyFileHandler(folder)
        _handler.setFormatter(_formatter)
        logger.addHandler(_handler)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    return folder / LOG_NAME


def set_debug(on: bool) -> None:
    logging.getLogger(_ROOT).setLevel(logging.DEBUG if on else logging.INFO)


def debug_on() -> bool:
    return logging.getLogger(_ROOT).level == logging.DEBUG


def add_secrets(values: Iterable[str]) -> None:
    """Values to mask in every log line from now on (API keys, saved passwords)."""
    _formatter.add_secrets(values)


def stop_logging() -> None:
    """Close the log file (tests, and before the folder is moved)."""
    global _handler
    if _handler is not None:
        logging.getLogger(_ROOT).removeHandler(_handler)
        _handler.close()
        _handler = None


def tail(path: Path, lines: int = 40) -> list[str]:
    """The last ``lines`` lines of a log file ([] if there is none yet)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]
