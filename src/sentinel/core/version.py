"""Which build of Sentinel is running: package version plus the git commit, if any.

Read from the checkout's ``.git`` folder directly (no ``git`` process), so it costs
nothing at start-up. ``None`` outside a git checkout (an installed wheel).
"""

from __future__ import annotations

from pathlib import Path

import sentinel


def _git_dir(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        candidate = folder / ".git"
        if candidate.is_dir():
            return candidate
    return None


def commit(start: Path | None = None) -> str | None:
    """Short commit hash of the checkout Sentinel runs from, if it is one."""
    git = _git_dir(start or Path(sentinel.__file__).resolve().parent)
    if git is None:
        return None
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head[:9]
        ref = head[5:]
        ref_file = git / ref
        if ref_file.exists():
            return ref_file.read_text(encoding="utf-8").strip()[:9]
        packed = git / "packed-refs"
        for line in packed.read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0][:9]
    except OSError:
        return None
    return None


def describe(start: Path | None = None) -> str:
    """``0.0.1 (commit 1a2b3c4d5)`` or just ``0.0.1``."""
    sha = commit(start)
    return f"{sentinel.__version__} (commit {sha})" if sha else sentinel.__version__
