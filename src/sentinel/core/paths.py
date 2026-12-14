"""Where Sentinel keeps its data on this machine."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def sentinel_home(env: Mapping[str, str] | None = None) -> Path:
    """Root folder for settings and project workspaces.

    ``SENTINEL_HOME`` wins; otherwise ``%LOCALAPPDATA%\\Sentinel`` on Windows and
    ``~/.local/share/sentinel`` elsewhere. Kept outside the repository on purpose.
    """
    env = os.environ if env is None else env
    if explicit := env.get("SENTINEL_HOME"):
        return Path(explicit)
    if sys.platform == "win32" and (local := env.get("LOCALAPPDATA")):
        return Path(local) / "Sentinel"
    return Path.home() / ".local" / "share" / "sentinel"
