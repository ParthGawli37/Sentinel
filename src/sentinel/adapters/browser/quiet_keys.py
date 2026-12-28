"""Ctrl+C is for Sentinel, not for the browser it drives (ADR-061).

On Windows, Ctrl+C reaches every program in the window at once. The browser's driver took
it as "quit", so stopping one run killed the browser in the middle of a step. A program
started while its parent ignores Ctrl+C goes on ignoring it, so the driver is started that
way; Sentinel itself listens again right after.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from contextlib import contextmanager


@contextmanager
def no_ctrl_c() -> Generator[None]:
    """Programs started inside do not get Ctrl+C. Does nothing on other systems."""
    if sys.platform != "win32":
        yield
        return
    import ctypes

    ignore = ctypes.windll.kernel32.SetConsoleCtrlHandler
    ignore(None, True)
    try:
        yield
    finally:
        ignore(None, False)
