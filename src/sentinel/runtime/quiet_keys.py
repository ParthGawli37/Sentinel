"""Ctrl+C is the key for copying (ADR-063), so Windows must not turn it into "quit".

On Windows, Ctrl+C reaches every program in the window at once: it ended Sentinel's run,
and the browser's driver with it (ADR-061). A program that ignores it passes that on to the
programs it starts.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager

_lock = threading.Lock()
_inside = 0  # how many blocks are open: the last one to end listens again


@contextmanager
def no_ctrl_c() -> Generator[None]:
    """Sentinel, and the programs started inside, do not get Ctrl+C. Does nothing on other
    systems, where the terminal copies with other keys."""
    if sys.platform != "win32":
        yield
        return
    import ctypes

    global _inside
    ignore = ctypes.windll.kernel32.SetConsoleCtrlHandler
    with _lock:
        _inside += 1
        ignore(None, True)
    try:
        yield
    finally:
        with _lock:
            _inside -= 1
            if not _inside:
                ignore(None, False)
