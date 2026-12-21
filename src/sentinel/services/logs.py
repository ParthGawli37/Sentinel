"""LogService: Sentinel's own log file on this machine (ADR-025).

Start-up writes who is running (version, commit, update result) to
``<home>/logs/sentinel.log``; ``/logs`` shows its end; ``/debug on`` adds DEBUG lines.
Secrets (API keys, saved site passwords) are masked in every line.
"""

from __future__ import annotations

import logging
import os
import platform
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import BaseModel

from sentinel.core import logs
from sentinel.core.version import describe

log = logging.getLogger(__name__)


class LogView(BaseModel):
    path: str
    folder: str
    lines: list[str]
    debug: bool


class LogService:
    def __init__(self, home: Path, secrets: Callable[[], Iterable[str]] = lambda: ()) -> None:
        """``secrets`` gives every value to mask: provider keys and saved site passwords."""
        self._home = home
        self._secrets = secrets

    @property
    def path(self) -> Path:
        return self._home / "logs" / logs.LOG_NAME

    def start(self, *, debug: bool = False, update: str = "", command: str = "") -> Path:
        """Open the log file and write the start-up lines."""
        path = logs.setup_logging(self._home, debug=debug)
        logs.add_secrets(self._secrets())
        log.info(
            "Sentinel %s started%s on %s, Python %s",
            describe(),
            f" ({command})" if command else "",
            platform.platform(terse=True),
            sys.version.split()[0],
        )
        log.info("Update check: %s", update or os.environ.get("SENTINEL_UPDATE") or "not run")
        log.info("Data folder: %s", self._home)
        return path

    def view(self, lines: int = 40) -> LogView:
        return LogView(
            path=str(self.path),
            folder=str(self.path.parent),
            lines=logs.tail(self.path, lines),
            debug=logs.debug_on(),
        )

    def set_debug(self, on: bool) -> bool:
        logs.set_debug(on)
        log.info("Debug lines %s", "on" if on else "off")
        return on
