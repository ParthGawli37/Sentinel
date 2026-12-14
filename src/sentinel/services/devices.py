"""DeviceService: list Android devices and emulators ADB can see."""

from __future__ import annotations

from sentinel.adapters.android.adb import AdbClient, Device


class DeviceService:
    def __init__(self, adb: AdbClient) -> None:
        self._adb = adb

    def list(self) -> list[Device]:
        return self._adb.devices()
