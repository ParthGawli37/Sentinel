"""Read a runner's own results file into Sentinel's records (blueprint 6.1, "parse")."""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from xml.etree import ElementTree

from sentinel.history.automation import FrameworkResult, TestStatus

_ROW_ID = re.compile(r"\bTC_?ID=([^,}\]]+)", re.IGNORECASE)
_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_CHECK = re.compile(r"(?:Assertion(?:Error|FailedError)|ComparisonFailure)$")


def masker(secrets: list[str], redact: Callable[[str], str]) -> Callable[[str], str]:
    """``redact`` that also finds the secrets as XML writes them (``&`` as ``&amp;``)."""
    pairs = [(html.escape(s), s) for s in secrets if s and html.escape(s) != s]

    def mask(text: str) -> str:
        for written, secret in pairs:
            text = text.replace(written, secret)
        return redact(text)

    return mask


def _text(node: ElementTree.Element | None) -> str:
    return (node.text or "").strip() if node is not None else ""


def _row(method: ElementTree.Element) -> tuple[str, str]:
    """(short name of the data row, its test case ID). A row that is a map can hold a
    password, so only its ID is ever used."""
    values = [_text(v) for v in method.findall("./params/param/value")]
    if not values:
        return "", ""
    if found := _ROW_ID.search(values[0]):
        return found.group(1).strip(), found.group(1).strip()
    if any("=" in v or len(v) > 40 for v in values):
        return "", ""
    return ", ".join(values), ""


def _status(method: ElementTree.Element, attempts: int) -> TestStatus:
    said = method.get("status", "")
    if said == "PASS":
        return TestStatus.FLAKY if attempts > 1 else TestStatus.PASSED
    if said == "SKIP":
        return TestStatus.SKIPPED
    error = method.find("exception")
    kind = error.get("class", "") if error is not None else ""
    return TestStatus.FAILED if _CHECK.search(kind) else TestStatus.BROKEN


def _where(method: ElementTree.Element, class_name: str) -> str:
    """The deepest line of the test class in the error's trace."""
    trace = _text(method.find("./exception/full-stacktrace"))
    found = re.search(rf"at {re.escape(class_name)}\.[^(]*\(([^)]+:\d+)\)", trace)
    return found.group(1) if found else ""


def read_testng(xml: str, case_ids: dict[str, str] | None = None) -> list[FrameworkResult]:
    """The tests in a ``testng-results.xml``. ``case_ids``: ``Class.method`` -> the ID in
    the framework's own annotation. Set-up methods are left out; a test tried again
    counts once, with its number of attempts."""
    root = ElementTree.fromstring(_BAD_XML.sub("", xml))  # noqa: S314 - our own runner's file
    out: list[FrameworkResult] = []
    for test in root.iter("test"):
        tried: dict[tuple[str, str, str], int] = {}
        for group in test.findall("class"):
            class_name = group.get("name", "")
            short = class_name.rsplit(".", 1)[-1]
            for method in group.findall("test-method"):
                if method.get("is-config") == "true":
                    continue
                name = method.get("name", "")
                row, row_id = _row(method)
                key = (class_name, name, row)
                tried[key] = tried.get(key, 0) + 1
                if method.get("retried") == "true":
                    continue
                attempts = tried.pop(key)
                full = f"{short}.{name}"
                error = _text(method.find("./exception/message"))
                kind = method.find("exception")
                if not error and kind is not None:
                    error = kind.get("class", "").rsplit(".", 1)[-1]
                out.append(
                    FrameworkResult(
                        name=f"{full}[{row}]" if row else full,
                        title=method.get("description") or name,
                        case_id=row_id or (case_ids or {}).get(full, ""),
                        status=_status(method, attempts),
                        seconds=int(method.get("duration-ms", "0") or 0) / 1000,
                        attempts=attempts,
                        reason=error.splitlines()[0][:300] if error else "",
                        where=_where(method, class_name),
                    )
                )
    return out
