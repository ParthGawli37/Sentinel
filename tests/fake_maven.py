"""A stand-in for Maven: writes the results a real run left behind, and what it was given.

The results in ``fixtures/testng-results.xml`` come from a real `mvn test` of
``fixtures/maven-testng`` (TestNG 7.12, Surefire 3.5.6), with the stack traces cut short.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
RESULTS = (FIXTURES / "testng-results.xml").read_text("utf-8")

_SCRIPT = """
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
(here / "seen.json").write_text(json.dumps({"args": sys.argv[1:], "env": dict(os.environ)}))
print("[INFO]  T E S T S", flush=True)
mode = (here / "mode").read_text()
if mode == "hang":
    time.sleep(60)
if mode == "compile":
    print("[ERROR] COMPILATION ERROR :")
    print("[ERROR] /x/LoginTests.java:[12,5] ';' expected")
    sys.exit(1)
out = pathlib.Path("target/surefire-reports")
out.mkdir(parents=True, exist_ok=True)
(out / "testng-results.xml").write_bytes((here / "results.xml").read_bytes())
reports = pathlib.Path("reports"); reports.mkdir(exist_ok=True)
(reports / "own.html").write_text("own report")
print("signed in with " + os.environ.get("MANAGER_PASSWORD", "nothing"))
sys.exit(1)
"""


class FakeMaven:
    """``env`` puts it on PATH. ``seen()``: the arguments and environment it got."""

    def __init__(self, folder: Path) -> None:
        self.bin = folder / "maven bin"
        self.bin.mkdir(parents=True)
        (self.bin / "fake.py").write_text(_SCRIPT, "utf-8")
        unix = self.bin / "mvn"
        unix.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{self.bin / "fake.py"}" "$@"\n')
        unix.chmod(0o755)
        (self.bin / "mvn.cmd").write_text(f'@"{sys.executable}" "%~dp0fake.py" %*\n')
        self.set()

    @property
    def env(self) -> dict[str, str]:
        return {**os.environ, "PATH": str(self.bin)}

    def set(self, mode: str = "ok", results: str = RESULTS) -> None:
        (self.bin / "mode").write_text(mode)
        (self.bin / "results.xml").write_text(results, "utf-8")

    def seen(self) -> dict[str, object] | None:
        file = self.bin / "seen.json"
        return json.loads(file.read_text()) if file.exists() else None


def sample_framework(folder: Path) -> Path:
    """A copy of the sample project, so runs leave nothing in the repository."""
    root = folder / "my framework"
    shutil.copytree(FIXTURES / "maven-testng", root, ignore=shutil.ignore_patterns("target"))
    return root
