"""28 Dec: Ctrl+C on Windows killed the browser's driver in the middle of a step."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = """
import ctypes, pathlib, subprocess, sys, time
from sentinel.adapters.browser.quiet_keys import no_ctrl_c
out = pathlib.Path(sys.argv[1])
with no_ctrl_c():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"])
got = "not heard"
try:
    time.sleep(2)
    ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
    time.sleep(1)
except KeyboardInterrupt:
    got = "heard"
out.write_text(f"{got} {child.wait(20)}")
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows consoles only")
def test_ctrl_c_reaches_sentinel_but_not_the_browser(tmp_path: Path) -> None:
    out = tmp_path / "out.txt"
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)  # its own window, not the test run's
    subprocess.run(  # noqa: S603 - our own script
        [sys.executable, "-c", SCRIPT, str(out)], creationflags=flags, timeout=60, check=False
    )
    assert out.read_text() == "heard 0"
