"""DeviceService: Sentinel's own phone (ADR-048), other devices, and BlueStacks set up
automatically (ADR-027).

- ``list`` connects to a running BlueStacks first, so it shows up with no ``adb connect``.
- ``ready`` makes sure one device can take an app: it starts BlueStacks when it is
  closed and, after one yes from the person, switches its ADB on (BlueStacks restarts).
- ``open_app`` installs an APK and starts it. The person asked for this by giving the
  APK, so it is not a model action and needs no tool call.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from sentinel.adapters.android.adb import AdbClient, AdbError, Device
from sentinel.adapters.android.apk import read_apk
from sentinel.adapters.android.bluestacks import MANUAL, BlueStacks
from sentinel.adapters.android.emulator import (
    FREE_GB,
    MODERN,
    RELEASE,
    TERMS,
    AndroidEmulator,
    image_for,
)
from sentinel.ports.contracts import ApprovalDecision, ApprovalPort, ApprovalRequest
from sentinel.runtime.cancellation import CancellationToken
from sentinel.workspace.settings import SettingsStore

log = logging.getLogger(__name__)
NOT_SET_UP = 'My own Android phone is not set up. Say "use the built-in phone" to set it up.'
NO_DEVICE = (
    "No phone or emulator found. Install BlueStacks 5 (or start an emulator in Android "
    "Studio, or plug in a phone with USB debugging on) and try again."
)


LOCAL = ("127.0.0.1:", "localhost:")  # BlueStacks, reached over local ADB


class PhoneUnavailableError(AdbError):
    """Sentinel's own phone cannot be used now; another device may do."""

    def __init__(self, message: str, *, declined: bool = False) -> None:
        super().__init__(message)
        self.declined = declined


class Ready(BaseModel):
    serial: str
    notes: list[str] = []


def connect_bluestacks(bluestacks: BlueStacks | None) -> Callable[[AdbClient], None]:
    """A hook for AdbClient: when no device is attached, connect to a running BlueStacks."""

    def hook(adb: AdbClient) -> None:
        if bluestacks is None or not bluestacks.adb_on() or not bluestacks.running():
            return
        for serial in bluestacks.serials():
            if adb.connect(serial):
                log.info("connected to BlueStacks at %s", serial)

    return hook


# "": not asked yet. other: said no to the built-in one, so whatever is here (ADR-027).
Phone = Literal["", "built-in", "phone", "bluestacks", "other"]


class DeviceService:
    def __init__(
        self,
        adb: AdbClient,
        bluestacks: BlueStacks | None = None,
        *,
        emulator: AndroidEmulator | None = None,
        settings: SettingsStore | None = None,
        unattended: bool = False,
        wait: Callable[[float], None] = time.sleep,
        boot_seconds: int = 120,
        phone_seconds: int = 300,
    ) -> None:
        self._adb = adb
        self._bluestacks = bluestacks
        self._emulator = emulator
        self._settings = settings
        self._unattended = unattended  # scheduled runs: the phone's window stays hidden
        self._wait = wait
        self._boot_seconds = boot_seconds
        self._phone_seconds = phone_seconds
        self._instead = ""  # the device used while Sentinel's own phone cannot run

    def _ready_devices(self) -> list[Device]:
        return [d for d in self._adb.devices() if d.state == "device"]

    def connected(self) -> list[Device] | None:
        """Devices ready now, without starting or connecting anything; None when ADB
        cannot be run here (ADR-039)."""
        try:
            return self._ready_devices()
        except Exception:  # no adb on this PC, or it broke: just say so
            return None

    def list(self) -> list[Device]:
        devices = self._adb.devices()
        if not any(d.state == "device" for d in devices):
            connect_bluestacks(self._bluestacks)(self._adb)
            devices = self._adb.devices()
        return devices

    def ready(
        self,
        approvals: ApprovalPort,
        *,
        abis: Sequence[str] = (),
        tell: Callable[[str], None] = lambda _m: None,
        cancel: CancellationToken | None = None,
    ) -> Ready:
        """One device ready for an app: Sentinel's own phone (set up after one yes), else
        what the person chose or has here. ``abis``: the chips the app is built for."""
        choice = self.choice()
        self._instead = ""
        if choice == "phone":
            self._adb.serial = self._real_phone(self._adb)
            return Ready(serial=self._adb.serial)
        self._adb.serial = None
        if self._emulator is None or choice in ("bluestacks", "other"):
            return self._other_device(approvals, only_bluestacks=choice == "bluestacks")
        try:
            return self._own_phone(self._emulator, approvals, image_for(abis), tell, cancel)
        except PhoneUnavailableError as exc:
            tell(str(exc))
            self._adb.serial = None
            try:
                ready = self._other_device(approvals, only_bluestacks=choice == "built-in")
            except AdbError as other:
                raise AdbError(f"{exc}\n{other}") from other
        self._instead = ready.serial  # this session's runs use it too
        return ready

    def _other_device(self, approvals: ApprovalPort, *, only_bluestacks: bool) -> Ready:
        """A device that is already here, or BlueStacks, set up if it is not (ADR-027)."""
        found = [
            d for d in self._ready_devices() if not only_bluestacks or d.serial.startswith(LOCAL)
        ]
        if found:
            self._adb.serial = found[0].serial
            return Ready(serial=found[0].serial)
        bs = self._bluestacks
        if bs is None:
            raise AdbError(NO_DEVICE)
        notes: list[str] = []
        if not bs.adb_on():
            answer = approvals.request(
                ApprovalRequest(
                    action="turn on ADB in BlueStacks",
                    target="BlueStacks",
                    permission="modify",
                    reason="Sentinel needs ADB to install and control the app",
                    plain="turn on Android Debug Bridge (ADB) in BlueStacks' settings",
                    effect="BlueStacks closes and opens again; nothing else changes",
                    where=str(bs.paths.conf),
                )
            )
            if answer is not ApprovalDecision.ALLOW:
                raise AdbError("ADB is off in BlueStacks, so I can't reach it. " + MANUAL)
            if bs.running():
                bs.stop()
                self._wait(3)
            bs.turn_on_adb()
            log.info("turned on ADB in BlueStacks (%s)", bs.paths.conf)
            notes.append("Turned on ADB in BlueStacks.")
        if not bs.running():
            bs.start()
            notes.append("Started BlueStacks.")
        waited = 0
        while waited <= self._boot_seconds:
            for serial in bs.serials():
                if self._adb.connect(serial):
                    self._adb.serial = serial
                    if self._adb.booted():
                        log.info("BlueStacks ready at %s after %d s", serial, waited)
                        return Ready(serial=serial, notes=notes)
            self._adb.serial = None
            self._wait(3)
            waited += 3
        raise AdbError(
            f"BlueStacks did not answer within {self._boot_seconds} seconds. "
            "Check that it finished starting, then try again."
        )

    # -- Sentinel's own phone (ADR-048) ---------------------------------------------------
    def _own_phone(
        self,
        emulator: AndroidEmulator,
        approvals: ApprovalPort,
        api: int,
        tell: Callable[[str], None],
        cancel: CancellationToken | None,
    ) -> Ready:
        if not emulator.installed(api):
            self._set_up(emulator, approvals, api, tell, cancel)
        self._adb.use(emulator.adb)
        self.choose("built-in")
        return Ready(serial=self._start(emulator, self._adb, api, tell, cancel))

    def _set_up(
        self,
        emulator: AndroidEmulator,
        approvals: ApprovalPort,
        api: int,
        tell: Callable[[str], None],
        cancel: CancellationToken | None,
    ) -> None:
        pc = emulator.pc()
        if pc.firmware is False and not pc.hypervisor:
            raise PhoneUnavailableError(
                "I can't run my own Android phone yet: virtualisation is off on this PC. Turn "
                "it on in the BIOS (named SVM on AMD, VT-x on Intel), then ask me again."
            )
        if pc.free_gb < FREE_GB:
            raise PhoneUnavailableError(
                f"I can't set up my own Android phone: it needs {FREE_GB} GB of free disk and "
                f"this PC has {pc.free_gb:.0f} GB."
            )
        try:
            gb = sum(a.size for _n, a, _f, _p in emulator.missing(api)) / 1e9
        except AdbError as exc:
            raise PhoneUnavailableError(f"I can't set up my own Android phone now. {exc}") from exc
        slow = (
            f"; this PC has {pc.ram_gb:.0f} GB of memory and Google advises 16, so it may be slow"
            if pc.ram_gb < 15
            else ""
        )
        answer = approvals.request(
            ApprovalRequest(
                action="set up my own Android phone",
                target="Sentinel's own phone",
                permission="execute",
                reason="So you need no phone and no BlueStacks",
                plain=f"set up its own Android {RELEASE[api]} phone on this PC (Google's emulator)",
                effect=f"downloads {gb:.1f} GB once, uses up to {FREE_GB} GB of disk{slow}. "
                "A yes also accepts Google's licence",
                where=f"Licence: {TERMS}",
            )
        )
        if answer is not ApprovalDecision.ALLOW:
            if not self._unattended:
                self.choose("other")
            raise PhoneUnavailableError(
                'OK, not setting up my own phone. Say "use the built-in phone" if you change '
                "your mind.",
                declined=True,
            )
        if pc.hypervisor is False:
            self._windows_feature(emulator, approvals)
        said: dict[str, int] = {}

        def percent(name: str, done: int) -> None:
            if done // 25 > said.get(name, -1):
                said[name] = done // 25
                tell(f"Downloading {name}: {done // 25 * 25}%")

        emulator.install(api, percent, lambda: cancel is not None and cancel.cancelled)
        log.info("set up the built-in phone, Android %s", RELEASE[api])
        if why := emulator.usable():
            raise PhoneUnavailableError(f"My own Android phone can't run on this PC yet: {why}")

    def _windows_feature(self, emulator: AndroidEmulator, approvals: ApprovalPort) -> None:
        answer = approvals.request(
            ApprovalRequest(
                action="turn on Windows Hypervisor Platform",
                target="Windows",
                permission="modify",
                reason="The Android phone needs it to run at normal speed",
                plain="turn on Windows Hypervisor Platform, a Windows feature the phone needs",
                effect="shows a Windows admin prompt and may need a restart; an old BlueStacks "
                "may need its Hyper-V version afterwards",
                where="Windows features",
            )
        )
        if answer is not ApprovalDecision.ALLOW:
            raise PhoneUnavailableError(
                "Without Windows Hypervisor Platform my own phone can't run.", declined=True
            )
        code = emulator.enable_feature()
        if code not in (0, 3010):  # 3010: done, restart needed
            raise PhoneUnavailableError(
                "Windows did not turn on Windows Hypervisor Platform. You can do it by hand: "
                'open "Turn Windows features on or off" and tick it.'
            )
        if not emulator.pc().hypervisor:
            raise AdbError(
                "Windows Hypervisor Platform is on. Restart the PC, then drop the app in again: "
                "I carry on from there."
            )

    def _start(
        self,
        emulator: AndroidEmulator,
        adb: AdbClient,
        api: int,
        tell: Callable[[str], None] = lambda _m: None,
        cancel: CancellationToken | None = None,
    ) -> str:
        """The phone open and booted; its serial. ``adb`` is left pointing at it."""
        now = emulator.running()
        if now is not None and now[1] != api:
            emulator.stop()  # the other Android version is open
            now = None
        if now is None:
            tell("Starting my Android phone")
            serial = emulator.start(api, show=self.shown() and not self._unattended)
        else:
            serial = now[0]
            emulator.own()  # left open by a Sentinel that is gone
        adb.serial = serial
        waited = 0
        while not adb.booted():
            if cancel is not None and cancel.cancelled:
                raise AdbError("Stopped. The phone keeps starting; ask again in a moment.")
            if waited >= self._phone_seconds or (waited >= 30 and emulator.running() is None):
                adb.serial = None
                why = emulator.why()
                raise PhoneUnavailableError(
                    "My Android phone did not start."
                    + (f" It said: {why}" if why else "")
                    + " A virtual machine, antivirus or game anti-cheat program can block it."
                )
            self._wait(2)
            waited += 2
        log.info("built-in phone ready at %s after %d s", serial, waited)
        return serial

    def pick(self, adb: AdbClient, apk: str = "") -> str | None:
        """The device a run uses: the one that was chosen, started if it is Sentinel's
        own. None = no choice made, so whatever is connected. ``apk``: the project's app,
        which decides the Android version."""
        choice = self.choice()
        emulator = self._emulator
        if self._instead:
            return self._instead
        if choice == "phone":
            return self._real_phone(adb)
        if choice != "built-in" or emulator is None or not emulator.installed():
            return None
        if apk and Path(apk).is_file():
            api = image_for(read_apk(Path(apk)).abis)
            if not emulator.installed(api):
                raise AdbError(
                    f"This app needs Android {RELEASE[api]} on my phone, which is not set up "
                    "yet. Drop the app file in again and I set it up."
                )
        else:
            now = emulator.running()
            api = now[1] if now else emulator.versions()[0]
        return self._start(emulator, adb, api)

    def _real_phone(self, adb: AdbClient) -> str:
        real = [d for d in adb.devices() if d.state == "device" and not d.emulator]
        if not real:
            raise AdbError(
                "You chose your own phone, but none is connected. Plug it in with USB debugging "
                'on, or say "use the built-in phone".'
            )
        return real[0].serial

    def refresh_app(self, adb: AdbClient, apk: str) -> str:
        """Install the project's APK on Sentinel's own phone when it is not there yet or
        the file changed; "" when there was nothing to do."""
        file = Path(apk)
        emulator = self._emulator
        if not self.own_phone() or self._instead or emulator is None or not file.is_file():
            return ""
        package = read_apk(file).package
        if emulator.has_app(package, file) and adb.has(package):
            return ""
        adb.install(file)
        emulator.note_app(package, file)
        return f"Installed {file.name} first."

    def set_up(
        self,
        approvals: ApprovalPort,
        tell: Callable[[str], None],
        cancel: CancellationToken | None = None,
    ) -> None:
        """Set up (after one yes) and open Sentinel's own phone, and use it from now on."""
        if self._emulator is None:
            raise AdbError("My own Android phone works only on Windows for now.")
        api = next(iter(self._emulator.versions()), MODERN)
        self._own_phone(self._emulator, approvals, api, tell, cancel)

    def is_own(self, serial: str) -> bool:
        now = self._emulator.running() if self._emulator is not None else None
        return now is not None and now[0] == serial

    def close_phone(self) -> None:
        if self._emulator is None or not self._emulator.stop():
            raise AdbError("My own Android phone is not open.")

    def own_phone(self) -> bool:
        """Sentinel's own phone is set up and is the one in use."""
        return (
            self._emulator is not None
            and self.choice() == "built-in"
            and self._emulator.installed()
        )

    def choice(self) -> Phone:
        said = self._settings.load().phone if self._settings is not None else ""
        return said if said in ("built-in", "phone", "bluestacks", "other") else ""

    def choose(self, phone: Phone) -> None:
        if self._settings is not None and self.choice() != phone:
            self._settings.save(self._settings.load().model_copy(update={"phone": phone}))
        self._adb.serial, self._instead = None, ""

    def shown(self) -> bool:
        return self._settings is None or self._settings.load().show_phone

    def show(self, on: bool) -> bool:
        """Show or hide the phone's window. An open phone closes, so its next start is the
        new way; it keeps its state. Returns whether it was open."""
        if self._settings is not None:
            self._settings.save(self._settings.load().model_copy(update={"show_phone": on}))
        return self._emulator is not None and self._emulator.stop()

    def fresh(self) -> None:
        if self._emulator is None or not self._emulator.installed():
            raise AdbError(NOT_SET_UP)
        self._emulator.wipe()

    def remove(self) -> float:
        """Delete the built-in phone and its downloads; returns the GB freed."""
        if self._emulator is None or not self._emulator.root.exists():
            raise AdbError(NOT_SET_UP)
        freed = self._emulator.remove()
        self.choose("other")
        return freed

    def close(self) -> None:
        """Sentinel is closing: close its phone too, unless another Sentinel uses it."""
        if self._emulator is not None and self._emulator.owned():
            self._emulator.stop()

    def open_app(self, apk: Path, package: str) -> str:
        """Install (or update) the APK and start the app."""
        result = self._adb.install(apk)
        log.info("installed %s: %s", apk.name, result[-200:])
        self._adb.clear_logs()
        self._adb.launch(package)
        if self._emulator is not None and self.own_phone() and not self._instead:
            self._emulator.note_app(package, apk)
        return result
