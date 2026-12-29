"""Read an APK's package name, version and app name without Android tools.

An APK is a zip; its ``AndroidManifest.xml`` is Android's binary XML. Only the string
pool and start tags are read: ``manifest`` gives the package and version, and
``application`` the label when it is written as plain text. A label that points to a
resource (most release builds) falls back to the file name.
"""

from __future__ import annotations

import re
import struct
import zipfile
from pathlib import Path

from pydantic import BaseModel

from sentinel.adapters.android.adb import AdbError

_XML = 0x0003
_STRINGS = 0x0001
_START = 0x0102
_UTF8 = 0x100
_NONE = 0xFFFFFFFF
_TYPE_STRING = 0x03


class ApkInfo(BaseModel):
    path: str
    package: str
    version: str = ""
    label: str = ""
    abis: list[str] = []  # chips its native libraries are built for; empty = any

    @property
    def name(self) -> str:
        """The app's name for people: its label, else one made from the file name."""
        return self.label or _from_file(Path(self.path).stem) or self.package


def _from_file(stem: str) -> str:
    words = re.sub(r"[-_.]+", " ", stem)
    words = re.sub(r"\b(v?\d+(\s\d+)*|release|debug|signed|unsigned|apk)\b", "", words, flags=re.I)
    return " ".join(words.split()).strip()


def _string(data: bytes, at: int, utf8: bool) -> str:
    if utf8:
        n = data[at]
        at += 2 if n & 0x80 else 1  # length in characters, then in bytes
        size = data[at]
        if size & 0x80:
            size = ((size & 0x7F) << 8) | data[at + 1]
            at += 1
        at += 1
        return data[at : at + size].decode("utf-8", "replace")
    (n,) = struct.unpack_from("<H", data, at)
    at += 2
    if n & 0x8000:
        (low,) = struct.unpack_from("<H", data, at)
        n = ((n & 0x7FFF) << 16) | low
        at += 2
    return data[at : at + 2 * n].decode("utf-16-le", "replace")


def _pool(data: bytes, start: int) -> list[str]:
    header_size, _size, count, _styles, flags, strings_at, _ = struct.unpack_from(
        "<HIIIIII", data, start + 2
    )
    utf8 = bool(flags & _UTF8)
    offsets = struct.unpack_from(f"<{count}I", data, start + header_size)
    return [_string(data, start + strings_at + o, utf8) for o in offsets]


def parse_manifest(data: bytes) -> dict[str, str]:
    """``package``, ``versionName`` and ``label`` (when plain text) from binary XML."""
    if len(data) < 8 or struct.unpack_from("<H", data, 0)[0] != _XML:
        raise AdbError("This APK's AndroidManifest.xml is not Android binary XML.")
    strings: list[str] = []
    found: dict[str, str] = {}
    at = struct.unpack_from("<H", data, 2)[0]
    while at + 8 <= len(data):
        kind, header_size, size = struct.unpack_from("<HHI", data, at)
        if size < 8:
            break
        if kind == _STRINGS:
            strings = _pool(data, at)
        elif kind == _START and strings:
            name_i, attr_start, attr_size, count = struct.unpack_from(
                "<IHHH", data, at + header_size + 4
            )
            tag = strings[name_i] if name_i < len(strings) else ""
            first = at + header_size + attr_start
            for i in range(count):
                _ns, a_name, raw, _sz, _r, dtype, value = struct.unpack_from(
                    "<IIIHBBI", data, first + i * attr_size
                )
                key = strings[a_name] if a_name < len(strings) else ""
                text = strings[raw] if raw != _NONE and raw < len(strings) else ""
                if not text and dtype == _TYPE_STRING and value < len(strings):
                    text = strings[value]
                if tag == "manifest" and key in ("package", "versionName") and text:
                    found[key] = text
                if tag == "application" and key == "label" and text:
                    found["label"] = text
            if tag == "application":
                break
        at += size
    return found


def read_apk(path: Path) -> ApkInfo:
    path = path.expanduser()
    if not path.is_file():
        raise AdbError(f"APK not found: {path}")
    try:
        with zipfile.ZipFile(path) as z:
            data = z.read("AndroidManifest.xml")
            abis = sorted({n.split("/")[1] for n in z.namelist() if re.match(r"lib/[^/]+/.+", n)})
    except (zipfile.BadZipFile, KeyError) as exc:
        raise AdbError(f"{path.name} is not an Android app file (no AndroidManifest.xml).") from exc
    found = parse_manifest(data)
    if not found.get("package"):
        raise AdbError(f"Could not find the package name inside {path.name}.")
    return ApkInfo(
        path=str(path.resolve()),
        package=found["package"],
        version=found.get("versionName", ""),
        label=found.get("label", ""),
        abis=abis,
    )
