"""The launcher scripts start Sentinel from any folder (ADR-013)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")


def _run(args: list[str], tmp_path: Path) -> str:
    env = {**os.environ, "SENTINEL_HOME": str(tmp_path / "home"), "SENTINEL_KEYRING": "off"}
    done = subprocess.run(  # noqa: S603 - fixed arguments from this test
        args, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout + done.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")
def test_windows_launcher(tmp_path: Path) -> None:
    script = str(REPO / "scripts" / "sentinel.cmd")
    assert "sentinel 0." in _run(["cmd", "/c", script, "--no-update", "version"], tmp_path)
    out = _run(["cmd", "/c", script, "version"], tmp_path)
    assert "Checking for updates" in out and "sentinel 0." in out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher")
def test_posix_launcher(tmp_path: Path) -> None:
    script = str(REPO / "scripts" / "sentinel.sh")
    assert "sentinel 0." in _run(["sh", script, "--no-update", "version"], tmp_path)
