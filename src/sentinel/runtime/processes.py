"""Is a process still running? Used to tell a job another Sentinel window is driving
from one a crash left behind (ADR-025)."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from typing import Any

_STILL_ACTIVE = 259
_QUERY_LIMITED = 0x1000


def is_alive(pid: int) -> bool:
    """True when ``pid`` names a running process. Never signals or stops it."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)  # signal 0 only checks; on Windows os.kill would end the process
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, owned by someone else
    return True


def _alive_windows(pid: int) -> bool:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    win_dll: Any = getattr(ctypes, "WinDLL")  # noqa: B009 - absent outside Windows
    kernel32: Any = win_dll("kernel32", use_last_error=True)
    open_process: Callable[[int, bool, int], int] = kernel32.OpenProcess
    exit_code: Callable[[int, Any], int] = kernel32.GetExitCodeProcess
    close: Callable[[int], int] = kernel32.CloseHandle
    handle = open_process(_QUERY_LIMITED, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not exit_code(handle, ctypes.byref(code)):
            return False
        return code.value == _STILL_ACTIVE
    finally:
        close(handle)
