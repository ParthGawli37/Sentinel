"""28 Dec: typing during a run did not reach it. Real keys in a real Windows console."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = r"""
import ctypes, pathlib, sys, threading, time
from ctypes import wintypes
import sentinel.interfaces.cli.app as cli
from sentinel.ports import ApprovalRequest
from sentinel.runtime.cancellation import CancellationToken

class Key(ctypes.Structure):
    _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("vk", wintypes.WORD),
                ("scan", wintypes.WORD), ("char", wintypes.WCHAR), ("state", wintypes.DWORD)]

class Record(ctypes.Structure):
    _fields_ = [("kind", wintypes.WORD), ("key", Key)]

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.GetStdHandle.restype = wintypes.HANDLE
k32.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                   ctypes.POINTER(wintypes.DWORD)]

def press(text):
    records = (Record * len(text))(*[Record(1, Key(True, 1, 0, 0, c, 0)) for c in text])
    n = wintypes.DWORD()
    if not k32.WriteConsoleInputW(k32.GetStdHandle(-10), records, len(text), ctypes.byref(n)):
        raise ctypes.WinError(ctypes.get_last_error())

lines, token = [], CancellationToken()

def overhear(said):
    lines.append(said)
    token.say(said)
    return ""

def work(cancel):
    time.sleep(0.5)
    for c in "pick B first\r":
        press(c)
        time.sleep(0.02)
    time.sleep(1)
    press("Done:\r1. one\r2. two\r")
    time.sleep(1)
    k32.GenerateConsoleCtrlEvent(0, 0)  # Ctrl+C copies: it stops nothing (ADR-063)
    lines.append(f"stopped by Ctrl+C {cancel.wait(1)}")
    threading.Timer(1, press, ["\x03yes\r"]).start()
    request = ApprovalRequest(action="a", target="t", permission="review")
    lines.append(cli.ConsoleApprovalPort(cli.console).request(request).value)
    press("\x1b")
    stopped = cancel.wait(10)
    time.sleep(1)  # the step it was in
    lines.append(f"stopped {stopped}")
    return "result"

out = pathlib.Path(sys.argv[1])
try:
    got = cli._background(work, cancel=token, overhear=overhear)
    lines.append(got)
except BaseException as exc:
    lines.append(repr(exc))
out.write_text(repr(lines), encoding="utf-8")
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows consoles only")
def test_typed_lines_and_esc_reach_the_run_and_ctrl_c_does_not(tmp_path: Path) -> None:
    out = tmp_path / "out.txt"
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.run(  # noqa: S603 - our own script
        [sys.executable, "-c", SCRIPT, str(out)], creationflags=flags, timeout=90, check=False
    )
    assert out.read_text(encoding="utf-8") == repr(
        [
            "pick B first",
            "Done:\n1. one\n2. two",
            "stopped by Ctrl+C False",
            "allow",
            "stopped True",
            "result",
        ]
    )
