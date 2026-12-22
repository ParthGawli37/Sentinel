"""DeviceService: Android devices and emulators, BlueStacks set up automatically (ADR-027).

- ``list`` connects to a running BlueStacks first, so it shows up with no ``adb connect``.
- ``ready`` makes sure one device can take an app: it starts BlueStacks when it is
  closed and, after one yes from the person, switches its ADB on (BlueStacks restarts).
- ``open_app`` installs an APK and starts it. The person asked for this by giving the
  APK, so it is not a model action and needs no tool call.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from sentinel.adapters.android.adb import AdbClient, AdbError, Device
from sentinel.adapters.android.bluestacks import MANUAL, BlueStacks
from sentinel.ports.contracts import ApprovalDecision, ApprovalPort, ApprovalRequest

log = logging.getLogger(__name__)
NO_DEVICE = (
    "No phone or emulator found. Install BlueStacks 5 (or start an emulator in Android "
    "Studio, or plug in a phone with USB debugging on) and try again."
)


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


class DeviceService:
    def __init__(
        self,
        adb: AdbClient,
        bluestacks: BlueStacks | None = None,
        *,
        wait: Callable[[float], None] = time.sleep,
        boot_seconds: int = 120,
    ) -> None:
        self._adb = adb
        self._bluestacks = bluestacks
        self._wait = wait
        self._boot_seconds = boot_seconds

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

    def ready(self, approvals: ApprovalPort) -> Ready:
        """One device ready for an app, setting up BlueStacks if that is what is here."""
        found = self._ready_devices()
        if found:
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

    def open_app(self, apk: Path, package: str) -> str:
        """Install (or update) the APK and start the app."""
        result = self._adb.install(apk)
        log.info("installed %s: %s", apk.name, result[-200:])
        self._adb.clear_logs()
        self._adb.launch(package)
        return result
