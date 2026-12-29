"""Sentinel's own Android phone: Google's emulator, set up and run by Sentinel (ADR-048).

Everything is in one folder (``<home>/android``), so an Android Studio on the same PC is
not touched and removing the phone removes one folder:

- ``sdk/``: the emulator, adb and an Android system image, downloaded from Google with
  the checksums of Google's own package lists.
- ``avd/``: the phone itself (its settings, apps and saved state).
- ``downloads/``: half-finished downloads, carried on the next time.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol
from xml.etree import ElementTree

import httpx2
from pydantic import BaseModel

from sentinel.adapters.android.adb import AdbError
from sentinel.runtime.processes import is_alive

BASE = "https://dl.google.com/android/repository/"
TERMS = "https://developer.android.com/studio/terms"
MODERN, ARM32 = 34, 30  # Android 14; Android 11, the image that also runs 32-bit ARM apps
RELEASE = {MODERN: "14", ARM32: "11"}
PORTS = (5580, 5582, 5584)
FREE_GB = 12  # two archives and their contents while setting up, then the phone's own data
_GB = 1024**3
_CHUNK = 1024 * 1024

Percent = Callable[[str, int], None]
Stopped = Callable[[], bool]


class Archive(BaseModel):
    url: str
    size: int
    sha1: str


class Pc(BaseModel):
    """What the emulator needs from this PC. ``None`` = could not be told."""

    ram_gb: float = 0
    free_gb: float = 0
    firmware: bool | None = None  # virtualisation switched on in the BIOS
    hypervisor: bool | None = None  # Windows Hypervisor Platform on and running


class Fetcher(Protocol):
    def text(self, url: str) -> str: ...

    def save(
        self, url: str, path: Path, size: int, percent: Callable[[int], None], stopped: Stopped
    ) -> None: ...


class HttpFetcher:
    """Downloads that carry on where they stopped (HTTP Range)."""

    def __init__(self, client: httpx2.Client | None = None) -> None:
        self._client = client or httpx2.Client(timeout=60, follow_redirects=True)

    def text(self, url: str) -> str:
        try:
            got = self._client.get(url)
            got.raise_for_status()
        except httpx2.HTTPError as exc:
            raise AdbError(f"Could not reach Google's Android downloads ({exc}).") from exc
        return got.text

    def save(
        self, url: str, path: Path, size: int, percent: Callable[[int], None], stopped: Stopped
    ) -> None:
        have = path.stat().st_size if path.is_file() else 0
        if have > size:
            path.unlink()
            have = 0
        if have == size:
            return
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with self._client.stream("GET", url, headers=headers) as got:
                got.raise_for_status()
                if have and got.status_code != 206:  # the server sent it all again
                    have = 0
                with path.open("ab" if have else "wb") as out:
                    for chunk in got.iter_bytes(_CHUNK):
                        out.write(chunk)
                        have += len(chunk)
                        percent(min(100, have * 100 // size))
                        if stopped():
                            raise AdbError(
                                "Download paused. Ask again and it carries on from here."
                            )
        except httpx2.HTTPError as exc:
            raise AdbError(
                f"The download broke off ({type(exc).__name__}). Ask again and it carries on "
                "from here."
            ) from exc


def find_archive(xml: str, package: str, host: str = "") -> Archive:
    """The newest stable archive of ``package`` in one of Google's package lists."""
    root = ElementTree.fromstring(xml)  # noqa: S314 - Google's list, over HTTPS
    best: tuple[tuple[int, ...], Archive] | None = None
    for p in root.iter("remotePackage"):
        channel = p.find("channelRef")
        if p.get("path") != package or channel is None or channel.get("ref") != "channel-0":
            continue
        revision = tuple(int(n.text or 0) for n in p.iterfind("revision/*") if n.tag != "preview")
        for a in p.iter("archive"):
            os_name, arch = a.findtext("host-os") or "", a.findtext("host-arch") or ""
            if os_name not in ("", host) or arch not in ("", "x64"):
                continue
            url, sha1 = a.findtext("complete/url"), a.findtext("complete/checksum")
            size = int(a.findtext("complete/size") or 0)
            if url and sha1 and size and (best is None or revision > best[0]):
                best = (revision, Archive(url=url, size=size, sha1=sha1.strip()))
    if best is None:
        raise AdbError(f"Google's package list has no {package} for this PC.")
    return best[1]


def image_for(abis: Sequence[str]) -> int:
    """The Android version whose image can run an app with these native libraries.
    None at all, or a 64-bit one: Android 14. Only 32-bit ones: Android 11."""
    if not abis or {"x86_64", "arm64-v8a"} & set(abis):
        return MODERN
    return ARM32


def read_pc(folder: Path) -> Pc:
    here = next((p for p in (folder, *folder.parents) if p.exists()), Path.cwd())
    pc = Pc(free_gb=shutil.disk_usage(here).free / _GB)
    if sys.platform == "win32":  # pragma: no cover - Windows only
        _read_windows(pc)
    else:
        pc.ram_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / _GB
        pc.firmware = pc.hypervisor = Path("/dev/kvm").exists()
    return pc


def _read_windows(pc: Pc) -> None:  # pragma: no cover - Windows only
    windll: Any = getattr(ctypes, "windll")  # noqa: B009 - absent elsewhere

    class Memory(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("load", ctypes.c_ulong),
            ("total", ctypes.c_ulonglong),
            *((f"rest{n}", ctypes.c_ulonglong) for n in range(6)),
        ]

    memory = Memory()
    memory.length = ctypes.sizeof(Memory)
    if windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        pc.ram_gb = memory.total / _GB
    try:  # WHvGetCapability(HypervisorPresent): what the emulator itself asks
        present, written = ctypes.c_uint32(0), ctypes.c_uint32(0)
        failed = windll.LoadLibrary("WinHvPlatform.dll").WHvGetCapability(
            0, ctypes.byref(present), 4, ctypes.byref(written)
        )
        pc.hypervisor = not failed and bool(present.value)
    except (OSError, AttributeError):
        pc.hypervisor = False
    # 21 = PF_VIRT_FIRMWARE_ENABLED; it means nothing while a hypervisor runs.
    pc.firmware = pc.hypervisor or bool(windll.kernel32.IsProcessorFeaturePresent(21))


def _run(cmd: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603
            list(cmd), capture_output=True, timeout=60, check=False, env=dict(env)
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


def _launch(cmd: Sequence[str], env: Mapping[str, str], log: Path) -> None:
    """Start the emulator on its own: Ctrl+C in Sentinel's window must not reach it."""
    flags = 0
    if sys.platform == "win32":  # pragma: no cover - Windows only
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    with log.open("wb") as out:
        subprocess.Popen(  # noqa: S603
            list(cmd),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            creationflags=flags,
            start_new_session=sys.platform != "win32",
        )


def _enable_windows_feature() -> int:  # pragma: no cover - Windows only
    """Turn on Windows Hypervisor Platform. Windows shows its own admin prompt."""
    script = (
        "$p = Start-Process dism.exe -Verb RunAs -Wait -PassThru -ArgumentList "
        "'/online /enable-feature /featurename:HypervisorPlatform /all /norestart'; "
        "exit $p.ExitCode"
    )
    done = subprocess.run(  # noqa: S603
        ["powershell", "-NoProfile", "-Command", script],  # noqa: S607
        capture_output=True,
        check=False,
    )
    return done.returncode


class AndroidEmulator:
    """The emulator's files and process. Network, processes and the PC's facts are
    injected so tests run anywhere."""

    def __init__(
        self,
        root: Path,
        *,
        fetch: Fetcher | None = None,
        run: Callable[[Sequence[str], Mapping[str, str]], tuple[int, str]] = _run,
        launch: Callable[[Sequence[str], Mapping[str, str], Path], None] = _launch,
        pc: Callable[[Path], Pc] = read_pc,
        enable_feature: Callable[[], int] = _enable_windows_feature,
        wait: Callable[[float], None] = time.sleep,
        windows: bool = sys.platform == "win32",
    ) -> None:
        self.root = root
        self._fetch = fetch
        self._run = run
        self._launch = launch
        self._pc = pc
        self.enable_feature = enable_feature
        self._wait = wait
        self._windows = windows
        self._sdk = root / "sdk"
        self._avds = root / "avd"
        self._owner = root / "owner.pid"

    # -- where things are ---------------------------------------------------------------
    @property
    def adb(self) -> str:
        return str(self._sdk / "platform-tools" / ("adb.exe" if self._windows else "adb"))

    @property
    def _exe(self) -> Path:
        return self._sdk / "emulator" / ("emulator.exe" if self._windows else "emulator")

    def _image(self, api: int) -> Path:
        return self._sdk / "system-images" / f"android-{api}" / "google_apis" / "x86_64"

    def installed(self, api: int | None = None) -> bool:
        if not (self._exe.is_file() and Path(self.adb).is_file()):
            return False
        return bool(self.versions()) if api is None else (self._image(api) / "system.img").is_file()

    def versions(self) -> list[int]:
        return [api for api in (MODERN, ARM32) if (self._image(api) / "system.img").is_file()]

    def pc(self) -> Pc:
        return self._pc(self.root)

    def _env(self) -> dict[str, str]:
        sdk = str(self._sdk)
        return {
            **os.environ,
            "ANDROID_HOME": sdk,
            "ANDROID_SDK_ROOT": sdk,
            "ANDROID_AVD_HOME": str(self._avds),
        }

    # -- setting up ---------------------------------------------------------------------
    def missing(self, api: int) -> list[tuple[str, Archive, Path, Path]]:
        """What still has to be downloaded: (name, archive, folder it makes, its parent)."""
        host = "windows" if self._windows else "linux"
        fetch = self._fetcher()
        wanted: list[tuple[str, Archive, Path, Path]] = []
        tools = [
            ("platform-tools", Path(self.adb), "platform-tools", "Android tools"),
            ("emulator", self._exe, "emulator", "the emulator"),
        ]
        if any(not made.is_file() for _p, made, _f, _n in tools):
            xml = fetch.text(BASE + "repository2-3.xml")
            for package, made, folder, name in tools:
                if not made.is_file():
                    wanted.append(
                        (name, find_archive(xml, package, host), self._sdk / folder, self._sdk)
                    )
        if not (self._image(api) / "system.img").is_file():
            xml = fetch.text(BASE + "sys-img/google_apis/sys-img2-3.xml")
            found = find_archive(xml, f"system-images;android-{api};google_apis;x86_64")
            found.url = "sys-img/google_apis/" + found.url
            image = self._image(api)
            wanted.append((f"Android {RELEASE[api]}", found, image, image.parent))
        return wanted

    def install(self, api: int, percent: Percent, stopped: Stopped = lambda: False) -> None:
        """Download, check and unpack what is missing. A stopped or broken download is
        kept and carried on; a finished part is never downloaded twice."""
        downloads = self.root / "downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        for name, archive, folder, parent in self.missing(api):
            file = downloads / Path(archive.url).name
            self._fetcher().save(
                BASE + archive.url, file, archive.size, lambda p, n=name: percent(n, p), stopped
            )
            if _sha1(file) != archive.sha1:
                file.unlink()
                raise AdbError(f"The download of {name} was damaged, so I deleted it. Ask again.")
            _unpack(file, folder, parent)
            file.unlink()

    def _fetcher(self) -> Fetcher:
        if self._fetch is None:
            self._fetch = HttpFetcher()
        return self._fetch

    def usable(self) -> str:
        """Why the emulator cannot run fast here, in its own words; "" when it can."""
        code, out = self._run([str(self._exe), "-accel-check"], self._env())
        lines = [ln.strip() for ln in out.splitlines()]
        said = [ln for ln in lines if ln and ln not in ("accel:", "accel") and not ln.isdigit()]
        return "" if code == 0 else " ".join(said) or "no hardware acceleration"

    def _create(self, api: int) -> str:
        """Write the phone's settings (a 1080 x 2340 phone) unless it exists."""
        name = f"sentinel-{api}"
        folder = self._avds / f"{name}.avd"
        config = folder / "config.ini"
        if config.is_file():
            return name
        folder.mkdir(parents=True, exist_ok=True)
        (self._avds / f"{name}.ini").write_text(
            f"avd.ini.encoding=UTF-8\npath={folder}\ntarget=android-{api}\n", encoding="utf-8"
        )
        values = {
            "avd.ini.encoding": "UTF-8",
            "AvdId": name,
            "avd.ini.displayname": f"Sentinel phone (Android {RELEASE[api]})",
            "abi.type": "x86_64",
            "hw.cpu.arch": "x86_64",
            "hw.cpu.ncore": str(max(2, min(4, (os.cpu_count() or 4) // 2))),
            "hw.ramSize": "3072" if self.pc().ram_gb >= 12 else "2048",
            "hw.lcd.width": "1080",
            "hw.lcd.height": "2340",
            "hw.lcd.density": "440",
            "hw.keyboard": "yes",
            "hw.mainKeys": "no",
            "hw.gpu.enabled": "yes",
            "hw.gpu.mode": "auto",
            "disk.dataPartition.size": "6G",
            "fastboot.forceFastBoot": "yes",
            "image.sysdir.1": f"system-images/android-{api}/google_apis/x86_64/",
            "tag.id": "google_apis",
            "target": f"android-{api}",
        }
        config.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
        return name

    # -- running ------------------------------------------------------------------------
    def _adb_run(self, *args: str) -> tuple[int, str]:
        return self._run([self.adb, *args], self._env())

    def running(self) -> tuple[str, int] | None:
        """(serial, Android version) of Sentinel's own phone when it is open. The name is
        checked, so another emulator is never taken for it."""
        if not self.installed():
            return None
        _code, out = self._adb_run("devices")
        for port in PORTS:
            serial = f"emulator-{port}"
            if serial not in out:
                continue
            _c, said = self._adb_run("-s", serial, "emu", "avd", "name")
            for api in RELEASE:
                if f"sentinel-{api}" in said.split():
                    return serial, api
        return None

    def start(self, api: int, *, show: bool) -> str:
        """Open the phone (a saved state makes this quick) and return its serial."""
        name = self._create(api)
        self._adb_run("start-server")  # also makes the key the emulator trusts
        _code, out = self._adb_run("devices")
        port = next((p for p in PORTS if f"emulator-{p}" not in out), None)
        if port is None:
            raise AdbError("Too many emulators are open. Close one and try again.")
        cmd = [str(self._exe), "-avd", name, "-port", str(port)]
        cmd += ["-no-audio", "-no-boot-anim", "-no-metrics"]
        if not show:
            cmd.append("-no-window")
        self._launch(cmd, self._env(), self.root / "emulator.log")
        self.own()
        return f"emulator-{port}"

    def why(self) -> str:
        """The emulator's own last error, when it did not start."""
        try:
            log = (self.root / "emulator.log").read_text("utf-8", "replace")
        except OSError:
            return ""
        errors = [ln for ln in log.splitlines() if ln.startswith(("ERROR", "FATAL"))]
        return errors[-1].split("|", 1)[-1].strip() if errors else ""

    # Which file each app came from; it goes with the phone when that is wiped.
    def _apps(self) -> tuple[Path, dict[str, str]]:
        now = self.running()
        file = self._avds / f"apps-{now[1] if now else 0}.json"
        try:
            return file, json.loads(file.read_text("utf-8"))
        except (OSError, ValueError):
            return file, {}

    def has_app(self, package: str, apk: Path) -> bool:
        return self._apps()[1].get(package) == _stamp(apk)

    def note_app(self, package: str, apk: Path) -> None:
        file, apps = self._apps()
        file.write_text(json.dumps({**apps, package: _stamp(apk)}), encoding="utf-8")

    def own(self) -> None:
        """This Sentinel closes the phone when it closes, unless another one still uses it."""
        owner = self._owner_pid()
        if owner == 0 or not is_alive(owner):
            self._owner.write_text(str(os.getpid()), encoding="utf-8")

    def owned(self) -> bool:
        return self._owner_pid() == os.getpid()

    def _owner_pid(self) -> int:
        try:
            return int(self._owner.read_text("utf-8"))
        except (OSError, ValueError):
            return 0

    def stop(self) -> bool:
        """Close the phone; it saves its state first. False when it was not open."""
        open_now = self.running()
        self._owner.unlink(missing_ok=True)
        if open_now is None:
            return False
        serial, api = open_now
        self._adb_run("-s", serial, "emu", "kill")
        # It leaves ADB before its process ends; a start before that would be refused.
        lock = self._avds / f"sentinel-{api}.avd" / "hardware-qemu.ini.lock"
        for _ in range(60):
            if serial not in self._adb_run("devices")[1] and not lock.exists():
                break
            self._wait(0.5)
        return True

    def wipe(self) -> None:
        """A phone as new: its apps, logins and saved state go. Android stays."""
        self.stop()
        _remove(self._avds, self._wait)

    def remove(self) -> float:
        """Delete everything Sentinel downloaded for the phone; returns the GB freed."""
        if self.installed():
            self.stop()
            self._adb_run("kill-server")  # its adb.exe is in the folder
        size = sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file())
        _remove(self.root, self._wait)
        return size / _GB


def _stamp(apk: Path) -> str:
    stat = apk.stat()
    return f"{apk.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"


def _sha1(file: Path) -> str:
    digest = hashlib.sha1(usedforsecurity=False)  # the checksum Google publishes
    with file.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _unpack(file: Path, folder: Path, parent: Path) -> None:
    """Unpack beside its place, then move it there: a half-unpacked one is never used."""
    beside = parent / f"{folder.name}.unpacking"
    shutil.rmtree(beside, ignore_errors=True)
    beside.mkdir(parents=True)
    with zipfile.ZipFile(file) as z:
        for info in z.infolist():
            made = z.extract(info, beside)
            mode = info.external_attr >> 16
            if mode and not info.is_dir() and sys.platform != "win32":
                Path(made).chmod(mode & 0o755)
    shutil.rmtree(folder, ignore_errors=True)
    (beside / folder.name).rename(folder)
    shutil.rmtree(beside, ignore_errors=True)


def _remove(folder: Path, wait: Callable[[float], None]) -> None:
    """Delete a folder; Windows frees files a moment after their program closed."""
    for _ in range(10):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        wait(1)
    raise AdbError(f"Some files are still in use, so I could not delete all of {folder}.")
