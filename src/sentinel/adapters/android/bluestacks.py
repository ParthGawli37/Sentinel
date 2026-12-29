"""BlueStacks 5 on Windows: find it, read and switch on its ADB, start it.

Where things are (BlueStacks 5, "nxt"):
- ``HKLM\\SOFTWARE\\BlueStacks_nxt``: ``InstallDir`` (HD-Player.exe, HD-Adb.exe) and
  ``DataDir``; ``bluestacks.conf`` sits in DataDir's parent folder.
- In bluestacks.conf: ``bst.enable_adb_access="1"`` turns ADB on, and each instance has
  ``bst.instance.<name>.status.adb_port`` (also ``.adb_port``): connect to
  ``127.0.0.1:<port>``.
BlueStacks rewrites the file when it closes, so it must not be running while ADB is
switched on.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel

from sentinel.adapters.android.adb import AdbError

ADB_KEY = "bst.enable_adb_access"
_PORT = re.compile(r'^bst\.instance\.([A-Za-z0-9_]+)\.(?:status\.)?adb_port="(\d+)"', re.M)
_INSTANCE = re.compile(r"^bst\.instance\.([A-Za-z0-9_]+)\.", re.M)
MANUAL = (
    "In BlueStacks, click the gear icon (Settings), open Advanced and turn on "
    "Android Debug Bridge (ADB). Then try again."
)


class BlueStacksPaths(BaseModel):
    install: Path
    conf: Path


def _registry() -> dict[str, str]:
    if sys.platform != "win32":
        return {}
    import winreg

    found: dict[str, str] = {}
    for sub in (r"SOFTWARE\BlueStacks_nxt", r"SOFTWARE\BlueStacks_msi5"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as key:
                for name in ("InstallDir", "DataDir"):
                    try:
                        value = winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        continue
                    if isinstance(value, str) and value.strip():
                        found[name] = value.strip()
        except OSError:
            continue
        if found:
            break
    return found


def find_bluestacks(
    registry: Callable[[], dict[str, str]] = _registry,
    env: Mapping[str, str] | None = None,
) -> BlueStacksPaths | None:
    """BlueStacks 5 from the registry, else its default folders; None if not installed."""
    env = os.environ if env is None else env
    reg = registry()
    installs = [reg.get("InstallDir", "")]
    confs = (
        [str(Path(reg["DataDir"].rstrip("\\/")).parent / "bluestacks.conf")]
        if (reg.get("DataDir"))
        else []
    )
    for base in (env.get("ProgramFiles"), "C:\\Program Files"):
        if base:
            installs.append(str(Path(base) / "BlueStacks_nxt"))
    for base in (env.get("ProgramData"), "C:\\ProgramData"):
        if base:
            confs.append(str(Path(base) / "BlueStacks_nxt" / "bluestacks.conf"))
    install = next((Path(p) for p in installs if p and (Path(p) / "HD-Player.exe").is_file()), None)
    conf = next((Path(p) for p in confs if Path(p).is_file()), None)
    if install is None or conf is None:
        return None
    return BlueStacksPaths(install=install, conf=conf)


def instances(conf: str) -> list[tuple[str, int]]:
    """Each instance with its ADB port, in the file's order (first is the main one)."""
    ports: dict[str, int] = {}
    for name, port in _PORT.findall(conf):
        ports.setdefault(name, int(port))
    order = list(dict.fromkeys(_INSTANCE.findall(conf)))
    return [(n, ports[n]) for n in order if n in ports]


def adb_enabled(conf: str) -> bool:
    m = re.search(rf'^{re.escape(ADB_KEY)}="([^"]*)"', conf, re.M)
    return bool(m and m.group(1) == "1")


def with_adb_on(conf: str) -> str:
    line = f'{ADB_KEY}="1"'
    new, n = re.subn(rf'^{re.escape(ADB_KEY)}="[^"]*"', line, conf, flags=re.M)
    if n:
        return new
    return conf + ("" if conf.endswith("\n") or not conf else "\n") + line + "\n"


def _tasklist(cmd: Sequence[str]) -> str:
    done = subprocess.run(list(cmd), capture_output=True, timeout=20, check=False)  # noqa: S603
    return done.stdout.decode("utf-8", "replace")


def _launch(cmd: Sequence[str]) -> None:
    subprocess.Popen(list(cmd), close_fds=True)  # noqa: S603


class BlueStacks:
    """One BlueStacks 5 install. Process calls are injected so tests run anywhere."""

    def __init__(
        self,
        paths: BlueStacksPaths,
        *,
        shell: Callable[[Sequence[str]], str] = _tasklist,
        launch: Callable[[Sequence[str]], None] = _launch,
    ) -> None:
        self.paths = paths
        self._shell = shell
        self._launch = launch

    @property
    def adb(self) -> str:
        return str(self.paths.install / "HD-Adb.exe")

    def _conf(self) -> str:
        try:
            return self.paths.conf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""

    def adb_on(self) -> bool:
        return adb_enabled(self._conf())

    def serials(self) -> list[str]:
        return [f"127.0.0.1:{port}" for _name, port in instances(self._conf())]

    def running(self) -> bool:
        out = self._shell(["tasklist", "/fi", "IMAGENAME eq HD-Player.exe", "/fo", "csv"])
        return "hd-player.exe" in out.lower()

    def start(self) -> None:
        found = instances(self._conf())
        args = [str(self.paths.install / "HD-Player.exe")]
        if found:
            args += ["--instance", found[0][0]]
        self._launch(args)

    def stop(self) -> None:
        self._shell(["taskkill", "/IM", "HD-Player.exe", "/F"])

    def turn_on_adb(self) -> None:
        """Switch ADB on in bluestacks.conf. BlueStacks must be closed first."""
        conf = self._conf()
        try:
            self.paths.conf.write_text(with_adb_on(conf), encoding="utf-8")
        except OSError as exc:
            raise AdbError(f"Could not change BlueStacks' settings file ({exc}). {MANUAL}") from exc
