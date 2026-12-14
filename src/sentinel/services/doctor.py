"""DoctorService: checks that the machine has what each Sentinel capability needs."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Sequence
from enum import StrEnum
from importlib.util import find_spec

from pydantic import BaseModel

from sentinel.adapters.android.adb import find_adb

MIN_PYTHON = (3, 12)
OLLAMA_URL = "http://127.0.0.1:11434/api/version"


class CheckStatus(StrEnum):
    OK = "ok"
    MISSING = "missing"
    WARN = "warn"


class Check(BaseModel):
    name: str
    needed_for: str
    status: CheckStatus
    detail: str
    required: bool = False


class DoctorReport(BaseModel):
    platform: str
    checks: list[Check]

    @property
    def healthy(self) -> bool:
        """True when every required check passes."""
        return all(c.status is CheckStatus.OK for c in self.checks if c.required)


Which = Callable[[str], str | None]
Runner = Callable[[Sequence[str]], str | None]
HttpGet = Callable[[str], bool]
ModuleCheck = Callable[[str], bool]


def _which(name: str) -> str | None:
    """PATH lookup; ADB is also found in the Android SDK folders."""
    if name == "adb":
        return find_adb()
    return shutil.which(name)


def _run(cmd: Sequence[str]) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv built from a known tool list
            list(cmd), capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (done.stdout or "") + (done.stderr or "")
    return out.strip() or None


def _http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=1) as resp:  # noqa: S310 - fixed localhost URL
            return 200 <= resp.status < 300
    except OSError:
        return False


def _has_module(name: str) -> bool:
    return find_spec(name) is not None


def _first_line(text: str) -> str:
    """First meaningful line of a tool's version output.

    The JVM prints a "Picked up JAVA_TOOL_OPTIONS" notice before its version; skip it.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    useful = [ln for ln in lines if not ln.startswith("Picked up ")]
    return (useful or lines or [""])[0]


# (display name, executable, version args, needed for)
_TOOLS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("uv", "uv", ("--version",), "Installing and running Sentinel"),
    ("Node.js", "node", ("--version",), "Appium, Newman, Playwright JS frameworks"),
    ("Java", "java", ("-version",), "Java test frameworks (TestNG, JUnit)"),
    ("ADB", "adb", ("version",), "Android devices and emulators"),
)


class DoctorService:
    """Reports the status of Python, tools, browsers and local model servers.

    Every probe is injectable so the service is testable without the real machine.
    """

    def __init__(
        self,
        *,
        which: Which = _which,
        run: Runner = _run,
        http_ok: HttpGet = _http_ok,
        has_module: ModuleCheck = _has_module,
        python_version: tuple[int, int, int] | None = None,
    ) -> None:
        self._which = which
        self._run = run
        self._http_ok = http_ok
        self._has_module = has_module
        self._python = python_version or (
            sys.version_info.major,
            sys.version_info.minor,
            sys.version_info.micro,
        )

    def check(self) -> DoctorReport:
        checks = [self._check_python()]
        checks.extend(self._check_tool(*tool) for tool in _TOOLS)
        checks.append(self._check_playwright())
        checks.append(self._check_ollama())
        return DoctorReport(platform=f"{platform.system()} {platform.release()}", checks=checks)

    def _check_python(self) -> Check:
        version = ".".join(str(p) for p in self._python)
        ok = self._python[:2] >= MIN_PYTHON
        want = ".".join(str(p) for p in MIN_PYTHON)
        return Check(
            name="Python",
            needed_for="Everything",
            status=CheckStatus.OK if ok else CheckStatus.MISSING,
            detail=version if ok else f"{version} (need {want}+)",
            required=True,
        )

    def _check_tool(self, name: str, exe: str, args: tuple[str, ...], needed_for: str) -> Check:
        path = self._which(exe)
        if path is None:
            return Check(
                name=name, needed_for=needed_for, status=CheckStatus.MISSING, detail="not found"
            )
        output = self._run([path, *args])
        if output is None:
            return Check(
                name=name,
                needed_for=needed_for,
                status=CheckStatus.WARN,
                detail=f"found at {path} but did not report a version",
            )
        return Check(
            name=name, needed_for=needed_for, status=CheckStatus.OK, detail=_first_line(output)
        )

    def _check_playwright(self) -> Check:
        if not self._has_module("playwright"):
            return Check(
                name="Playwright",
                needed_for="Browser testing",
                status=CheckStatus.MISSING,
                detail="run: uv sync",
            )
        return Check(
            name="Playwright",
            needed_for="Browser testing",
            status=CheckStatus.OK,
            detail=(
                "installed; uses Microsoft Edge on Windows, or run: "
                "uv run playwright install chromium"
            ),
        )

    def _check_ollama(self) -> Check:
        if self._http_ok(OLLAMA_URL):
            return Check(
                name="Ollama",
                needed_for="Optional offline models",
                status=CheckStatus.OK,
                detail="server answering on 127.0.0.1:11434",
            )
        return Check(
            name="Ollama",
            needed_for="Optional offline models",
            status=CheckStatus.WARN,
            detail="not running (optional)",
        )
