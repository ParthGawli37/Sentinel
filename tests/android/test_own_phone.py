"""Sentinel's own Android phone: set up once, start, use, close (ADR-048)."""

from __future__ import annotations

import hashlib
import io
import os
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import httpx2
import pytest

from sentinel.adapters.android import AdbClient, AdbError
from sentinel.adapters.android.apk import read_apk
from sentinel.adapters.android.emulator import (
    ARM32,
    MODERN,
    AndroidEmulator,
    HttpFetcher,
    Pc,
    find_archive,
    image_for,
    read_pc,
)
from sentinel.llm import FakeLLM
from sentinel.ports import ApprovalDecision, ApprovalRequest, RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.devices import DeviceService
from sentinel.services.words import plain_command
from sentinel.workspace.settings import SettingsStore
from tests.android.fake_adb import FakeAdb
from tests.android.test_bluestacks_and_apk import CONF, BlueStacksAdb, _bluestacks, _chat, make_apk

ON = CONF.replace('access="0"', 'access="1"')


def _zip(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


ZIPS = {
    "tools.zip": _zip({"platform-tools/adb.exe": "adb"}),
    "emu.zip": _zip({"emulator/emulator.exe": "emu"}),
    "sys-img/google_apis/img34.zip": _zip({"x86_64/system.img": "a14"}),
    "sys-img/google_apis/img30.zip": _zip({"x86_64/system.img": "a11"}),
}


def _package(path: str, file: str, *, host: str = "", major: int = 1, channel: int = 0) -> str:
    data = ZIPS.get(file) or ZIPS.get(f"sys-img/google_apis/{file}") or b"old"
    sha = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    where = f"<host-os>{host}</host-os><host-arch>x64</host-arch>" if host else ""
    return (
        f'<remotePackage path="{path}"><revision><major>{major}</major><minor>0</minor></revision>'
        f'<channelRef ref="channel-{channel}"/><archives><archive><complete>'
        f'<size>{len(data)}</size><checksum type="sha1">{sha}</checksum><url>{file}</url>'
        f"</complete>{where}</archive></archives></remotePackage>"
    )


TOOLS_XML = (
    "<r>"
    + _package("platform-tools", "tools.zip", host="windows")
    + _package("emulator", "old.zip", host="windows", major=1)
    + _package("emulator", "emu.zip", host="windows", major=3)
    + _package("emulator", "linux.zip", host="linux", major=3)
    + _package("emulator", "preview.zip", host="windows", major=9, channel=2)
    + "</r>"
)
IMAGES_XML = (
    "<r>"
    + _package("system-images;android-34;google_apis;x86_64", "img34.zip")
    + _package("system-images;android-30;google_apis;x86_64", "img30.zip")
    + "</r>"
)


class FakeGoogle:
    def __init__(self) -> None:
        self.saved: list[str] = []
        self.damaged = False
        self.offline = False

    def text(self, url: str) -> str:
        if self.offline:
            raise AdbError("Could not reach Google's Android downloads (offline).")
        return IMAGES_XML if "sys-img" in url else TOOLS_XML

    def save(
        self,
        url: str,
        path: Path,
        size: int,
        percent: Callable[[int], None],
        stopped: Callable[[], bool],
    ) -> None:
        if stopped():
            raise AdbError("Download paused.")
        name = url.split("/repository/", 1)[1]
        self.saved.append(name)
        path.write_bytes(b"x" if self.damaged else ZIPS[name])
        percent(50)
        percent(100)


class Phone:
    """The emulator's process and its adb: one phone that is open or not."""

    def __init__(self) -> None:
        self.open: dict[str, str] = {}  # serial -> name
        self.launched: list[list[str]] = []
        self.accel = (0, "accel:\n0\nWHPX is installed and usable.\naccel\n")
        self.starts = True

    def run(self, cmd: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
        assert env["ANDROID_AVD_HOME"].endswith("avd")
        match list(cmd[1:]):
            case ["-accel-check"]:
                return self.accel
            case ["devices"]:
                rows = "".join(f"{s}\tdevice\n" for s in self.open)
                return 0, "List of devices attached\n" + rows
            case ["-s", serial, "emu", "avd", "name"]:
                return 0, f"{self.open[serial]}\nOK\n"
            case ["-s", serial, "emu", "kill"]:
                del self.open[serial]
        return 0, ""

    def launch(self, cmd: Sequence[str], _env: Mapping[str, str], log: Path) -> None:
        self.launched.append(list(cmd))
        log.write_text("INFO | x\nERROR | no accelerator\n")
        if self.starts:
            self.open[f"emulator-{cmd[cmd.index('-port') + 1]}"] = cmd[cmd.index("-avd") + 1]


class PhoneAdb(FakeAdb):
    """Sentinel's ADB client talking to that phone, and to a real phone plugged in."""

    def __init__(self, phone: Phone) -> None:
        super().__init__(devices="List of devices attached\nREAL123 device model:Pixel\n")
        self.phone = phone
        self.apps: set[str] = set()
        self.serials: set[str] = set()

    def __call__(self, cmd: Sequence[str]) -> tuple[int, bytes]:
        args = list(cmd[1:])
        if args[0] == "-s":
            self.serials.add(args[1])
            args = args[2:]
        if args == ["shell", "getprop", "sys.boot_completed"]:
            return 0, b"1\n" if self.phone.open else b""
        if args[:3] == ["shell", "pm", "path"]:
            return (0, b"package:/data/app") if args[3] in self.apps else (1, b"")
        if args[0] == "install":
            self.apps.add("com.example.notes")
        return super().__call__(cmd)


class Yes:
    def __init__(self, *decisions: ApprovalDecision) -> None:
        self.decisions = list(decisions)
        self.asked: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request)
        return self.decisions.pop(0) if self.decisions else ApprovalDecision.ALLOW


GOOD = Pc(ram_gb=16, free_gb=100, firmware=True, hypervisor=True)


class Kit:
    def __init__(self, tmp: Path, pc: Pc = GOOD) -> None:
        self.google, self.phone, self.pc = FakeGoogle(), Phone(), pc
        self.enabled = 0
        self.settings = SettingsStore(tmp / "home")
        self.emulator = AndroidEmulator(
            tmp / "home" / "android",
            fetch=self.google,
            run=self.phone.run,
            launch=self.phone.launch,
            pc=lambda _f: self.pc,
            enable_feature=self.enable,
            wait=lambda _s: None,
            windows=True,
        )
        self.fake = PhoneAdb(self.phone)
        self.adb = AdbClient(adb="adb", run=self.fake)
        self.devices = self.service()

    def enable(self) -> int:
        self.enabled += 1
        return 3010

    def service(self, **kw: object) -> DeviceService:
        return DeviceService(
            self.adb,
            emulator=self.emulator,
            settings=self.settings,
            wait=lambda _s: None,
            **kw,  # type: ignore[arg-type]
        )


def test_first_time_one_yes_downloads_and_opens_the_phone(tmp_path: Path) -> None:
    kit, yes = Kit(tmp_path), Yes()
    said: list[str] = []
    ready = kit.devices.ready(yes, tell=said.append)
    assert ready.serial == "emulator-5580"
    assert len(yes.asked) == 1 and "Google's licence" in yes.asked[0].effect
    assert "developer.android.com/studio/terms" in yes.asked[0].where
    assert kit.google.saved == ["tools.zip", "emu.zip", "sys-img/google_apis/img34.zip"]
    assert "Downloading Android 14: 100%" in said and said[-1] == "Starting my Android phone"
    assert kit.settings.load().phone == "built-in"
    assert not list((kit.emulator.root / "downloads").iterdir())
    config = (kit.emulator.root / "avd" / "sentinel-34.avd" / "config.ini").read_text()
    assert "image.sysdir.1=system-images/android-34/google_apis/x86_64/" in config
    assert "hw.ramSize=3072" in config
    # Open already: no question, no second start. The plugged-in phone was never used.
    kit.devices.ready(yes)
    assert len(yes.asked) == 1 and len(kit.phone.launched) == 1
    assert "REAL123" not in kit.fake.serials


def test_a_no_is_remembered_and_the_other_device_is_used(tmp_path: Path) -> None:
    kit = Kit(tmp_path)
    bs, _windows, fake = _bluestacks(tmp_path, running=True, conf=ON)
    assert isinstance(fake, BlueStacksAdb)
    kit.adb = AdbClient(adb="adb", run=fake)
    devices = kit.service(bluestacks=bs)
    no = Yes(ApprovalDecision.DENY)
    assert devices.ready(no).serial == "127.0.0.1:5555"
    assert devices.choice() == "other" and kit.google.saved == []
    devices.ready(no)
    assert len(no.asked) == 1
    # A plugged-in phone is fine after a no, or when asked for by name.
    plugged = Kit(tmp_path / "c")
    assert plugged.devices.ready(Yes(ApprovalDecision.DENY)).serial == "REAL123"
    plugged.devices.choose("phone")
    assert plugged.devices.ready(Yes()).serial == plugged.adb.serial == "REAL123"
    # Nothing else here: the answer says how to come back to it.
    alone = Kit(tmp_path / "b")
    alone.fake.devices_out = "List of devices attached\n\n"
    with pytest.raises(AdbError, match="use the built-in phone"):
        alone.devices.ready(Yes(ApprovalDecision.DENY))


@pytest.mark.parametrize(
    ("pc", "why"),
    [
        (Pc(ram_gb=16, free_gb=100, firmware=False, hypervisor=False), "BIOS"),
        (Pc(ram_gb=16, free_gb=3, firmware=True, hypervisor=True), "this PC has 3 GB"),
    ],
)
def test_a_pc_that_cannot_run_it_is_told_before_any_download(
    tmp_path: Path, pc: Pc, why: str
) -> None:
    kit, yes = Kit(tmp_path, pc), Yes()
    kit.fake.devices_out = "List of devices attached\n\n"
    with pytest.raises(AdbError, match=why):
        kit.devices.ready(yes)
    assert not yes.asked and kit.google.saved == []


def test_windows_feature_is_asked_for_and_needs_a_restart(tmp_path: Path) -> None:
    pc = Pc(ram_gb=8, free_gb=100, firmware=True, hypervisor=False)
    kit, yes = Kit(tmp_path, pc), Yes()
    with pytest.raises(AdbError, match="Restart the PC"):
        kit.devices.ready(yes)
    assert "may be slow" in yes.asked[0].effect
    assert yes.asked[1].target == "Windows" and kit.enabled == 1 and kit.google.saved == []
    kit.pc = Pc(ram_gb=8, free_gb=100, firmware=True, hypervisor=True)
    assert kit.devices.ready(yes).serial == "emulator-5580" and kit.enabled == 1


def test_damaged_stopped_or_offline_download(tmp_path: Path) -> None:
    kit, yes = Kit(tmp_path), Yes()
    kit.google.damaged = True
    with pytest.raises(AdbError, match="was damaged"):
        kit.devices.ready(yes)
    assert not list((kit.emulator.root / "downloads").iterdir())
    kit.google.damaged = False
    cancel = CancellationToken()
    cancel.cancel()
    with pytest.raises(AdbError, match="paused"):
        kit.devices.ready(yes, cancel=cancel)
    kit.google.offline = True
    kit.fake.devices_out = "List of devices attached\n\n"
    with pytest.raises(AdbError, match="can't set up my own Android phone now"):
        kit.devices.ready(yes)


def test_when_it_does_not_start_the_reason_is_given_and_bluestacks_steps_in(tmp_path: Path) -> None:
    kit = Kit(tmp_path)
    kit.devices.ready(Yes())
    kit.emulator.stop()
    kit.phone.starts = False
    bs, _windows, fake = _bluestacks(tmp_path, running=True, conf=ON)
    fake.boot_checks = -20  # not booted while the own phone is waited for
    kit.adb = AdbClient(adb="adb", run=fake)
    devices = kit.service(bluestacks=bs)
    said: list[str] = []
    assert devices.ready(Yes(), tell=said.append).serial == "127.0.0.1:5555"
    assert "no accelerator" in said[-1] and "anti-cheat" in said[-1]
    # Runs in this session use it too; the choice itself stays for the next start.
    assert devices.pick(kit.adb) == "127.0.0.1:5555" and devices.choice() == "built-in"
    # Never a real phone that happens to be plugged in.
    alone = Kit(tmp_path / "b")
    alone.devices.ready(Yes())
    alone.emulator.stop()
    alone.phone.starts = False
    with pytest.raises(AdbError, match="did not start"):
        alone.devices.ready(Yes())


def test_a_run_starts_the_phone_and_installs_a_changed_app(tmp_path: Path) -> None:
    kit = Kit(tmp_path)
    kit.devices.ready(Yes())
    kit.devices.close()
    assert not kit.phone.open
    apk = make_apk(tmp_path)
    hidden = kit.service(unattended=True)
    adb = AdbClient(adb="adb", run=kit.fake, pick=lambda a: hidden.pick(a, str(apk)))
    assert adb.device() == "emulator-5580" and "-no-window" in kit.phone.launched[-1]
    assert "-no-window" not in kit.phone.launched[0]
    assert hidden.refresh_app(adb, str(apk)) == f"Installed {apk.name} first."
    assert hidden.refresh_app(adb, str(apk)) == ""
    os.utime(apk, (1, 1))  # a new build
    assert hidden.refresh_app(adb, str(apk)).startswith("Installed")
    hidden.choose("phone")
    assert hidden.refresh_app(adb, str(apk)) == ""
    assert hidden.pick(adb) == "REAL123"
    kit.fake.devices_out = "List of devices attached\n\n"
    with pytest.raises(AdbError, match="none is connected"):
        hidden.pick(adb)


def test_closing_waits_until_the_emulator_let_go_of_its_files(tmp_path: Path) -> None:
    kit = Kit(tmp_path)
    kit.devices.ready(Yes())
    lock = kit.emulator.root / "avd" / "sentinel-34.avd" / "hardware-qemu.ini.lock"
    lock.write_text("1")
    waits: list[float] = []

    def wait(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            lock.unlink()

    kit.emulator._wait = wait  # pyright: ignore[reportPrivateUsage]
    assert kit.emulator.stop() and len(waits) == 3


def test_an_app_for_32_bit_arm_gets_android_11(tmp_path: Path) -> None:
    assert image_for([]) == image_for(["arm64-v8a", "armeabi-v7a"]) == MODERN
    assert image_for(["armeabi-v7a"]) == ARM32
    apk = make_apk(tmp_path)
    with zipfile.ZipFile(apk, "a") as z:
        z.writestr("lib/armeabi-v7a/libapp.so", b"")
    assert read_apk(apk).abis == ["armeabi-v7a"]
    kit = Kit(tmp_path)
    kit.devices.ready(Yes())
    with pytest.raises(AdbError, match="needs Android 11"):
        kit.devices.pick(kit.adb, str(apk))
    kit.devices.ready(Yes(), abis=["armeabi-v7a"])  # the Android 14 one closes
    assert list(kit.phone.open.values()) == ["sentinel-30"]
    assert kit.google.saved.count("emu.zip") == 1


def test_another_emulator_or_another_sentinel_is_left_alone(tmp_path: Path) -> None:
    kit = Kit(tmp_path)
    kit.phone.open["emulator-5580"] = "Pixel_9"  # opened from Android Studio
    assert kit.devices.ready(Yes()).serial == "emulator-5582"
    owner = kit.emulator.root / "owner.pid"
    owner.write_text(str(os.getppid()))  # a Sentinel that is still running
    kit.devices.ready(Yes())
    kit.devices.close()
    assert "emulator-5582" in kit.phone.open
    owner.write_text("99999999")  # one that is gone
    kit.devices.ready(Yes())
    kit.devices.close()
    assert list(kit.phone.open.values()) == ["Pixel_9"]


def test_show_hide_fresh_and_remove_in_plain_words(tmp_path: Path) -> None:
    said = {
        "use the built-in phone": "built-in",
        "set up the emulator": "built-in",
        "open the emulator": "built-in",
        "use my phone": "phone",
        "use BlueStacks": "bluestacks",
        "hide the emulator": "hide",
        "show me the phone": "show",
        "close the emulator": "close",
        "start with a fresh phone": "fresh",
        "remove the emulator": "remove",
    }
    for words, what in said.items():
        assert plain_command(words) == f"/phone {what}", words
    assert plain_command("remove the phone number field") == ""

    kit = Kit(tmp_path)
    chat = _chat(tmp_path / "home", FakeLLM([]), kit.devices, kit.fake)
    session, sink = chat.start(), RecordingProgressSink()

    def say(text: str, yes: Yes | None = None) -> str:
        return chat.turn(session, text, approvals=yes or Yes(), sink=sink).text

    assert "not set up" in say("start with a fresh phone")
    assert "is open" in say("set up the emulator")
    assert "hidden from now on. I closed it" in say("hide the emulator")
    assert "is open" in say("use the built-in phone")
    assert "-no-window" in kit.phone.launched[-1]
    no = Yes(ApprovalDecision.DENY)
    assert say("start with a fresh phone", no) == "OK, nothing changed."
    assert no.asked[0].permission == "delete" and kit.phone.open
    assert "phone as new" in say("start with a fresh phone")
    assert not (kit.emulator.root / "avd").exists() and kit.emulator.installed()
    assert "BlueStacks" in say("use bluestacks") and kit.devices.choice() == "bluestacks"
    assert "That freed" in say("remove the emulator") and not kit.emulator.root.exists()


def test_archives_checksums_and_downloads_that_carry_on(tmp_path: Path) -> None:
    assert find_archive(TOOLS_XML, "emulator", "windows").url == "emu.zip"
    with pytest.raises(AdbError, match="has no emulator"):
        find_archive(TOOLS_XML, "emulator", "macosx")
    data = b"0123456789"
    ranges: list[str] = []

    def serve(request: httpx2.Request) -> httpx2.Response:
        ranges.append(request.headers.get("Range", ""))
        if request.url.path == "/gone":
            return httpx2.Response(404)
        start = int(ranges[-1][6:-1]) if ranges[-1] else 0
        return httpx2.Response(206 if start else 200, content=data[start:])

    fetch = HttpFetcher(httpx2.Client(transport=httpx2.MockTransport(serve)))
    file, seen = tmp_path / "a", list[int]()
    file.write_bytes(data[:4])
    fetch.save("https://x.test/a", file, 10, seen.append, lambda: False)
    assert file.read_bytes() == data and ranges == ["bytes=4-"] and seen[-1] == 100
    fetch.save("https://x.test/a", file, 10, seen.append, lambda: False)  # complete
    assert len(ranges) == 1
    with pytest.raises(AdbError, match="paused"):
        fetch.save("https://x.test/a", tmp_path / "b", 10, seen.append, lambda: True)
    with pytest.raises(AdbError, match="broke off"):
        fetch.save("https://x.test/gone", tmp_path / "c", 10, seen.append, lambda: False)
    with pytest.raises(AdbError, match="Could not reach"):
        fetch.text("https://x.test/gone")
    assert fetch.text("https://x.test/a") == "0123456789"
    assert read_pc(tmp_path / "not" / "there").free_gb > 0
