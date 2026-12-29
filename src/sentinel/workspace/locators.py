"""The locator map (ADR-030): how to find each element again, kept per page.

For every element Sentinel sees or uses it keeps a record: the page, the element's
name, its locators in order of strength (test id, id, name, role + label, text, CSS
path, XPath; on Android resource-id, content-desc, text) and how strong the best one
is. Replays and re-checks find elements by these locators. When the best one no
longer matches and a fallback does, the step is "healed": recorded and reported, never
silent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from sentinel.storage.db import Database

# Most to least stable. A key is used only when it picks exactly one element.
ORDER = ("testid", "id", "name", "desc", "role", "text", "css", "xpath")
_NAMES = {
    "testid": "test id",
    "id": "id",
    "name": "name",
    "desc": "content description",
    "role": "role + label",
    "text": "text",
    "css": "CSS path",
    "xpath": "XPath",
}
# Ids a framework makes up at run time ("ember123", ":r4:", "mui-17", long hex).
_GENERATED = re.compile(r"\d{3,}|[0-9a-f]{8,}|^(ember|react|mui|radix|ng-|:r)|^:", re.I)


class Strength(StrEnum):
    STRONG = "strong"
    MEDIUM = "medium"
    WEAK = "weak"


def clean(locators: dict[str, str]) -> dict[str, str]:
    """Only the keys that say something, in ORDER; a made-up id is dropped."""
    out: dict[str, str] = {}
    for key in ORDER:
        value = (locators.get(key) or "").strip()
        if not value or (key == "id" and _GENERATED.search(value)):
            continue
        out[key] = value[:200]
    return out


def strength(locators: dict[str, str]) -> Strength:
    if "testid" in locators or "id" in locators:
        return Strength.STRONG
    if "name" in locators or "desc" in locators or "role" in locators:
        return Strength.MEDIUM
    return Strength.WEAK


def best(locators: dict[str, str]) -> str:
    """'test id = save-btn': the strongest locator in words."""
    for key in ORDER:
        if key in locators:
            return f"{_NAMES[key]} = {locators[key]}"
    return "(none)"


def find(saved: dict[str, str], candidates: Sequence[dict[str, str]]) -> tuple[int, str] | None:
    """The index of the one candidate that the saved locators point at, and the key
    that found it, trying the strongest key first. None when no key finds exactly one."""
    for key in ORDER:
        want = saved.get(key)
        if not want:
            continue
        hits = [i for i, c in enumerate(candidates) if c.get(key) == want]
        if len(hits) == 1:
            return hits[0], key
    return None


HEALED = "Healed: "


def heal_note(saved: dict[str, str], key: str) -> str:
    """'' when the strongest locator still works; else what healed the step."""
    first = next((k for k in ORDER if k in saved), key)
    if key == first:
        return ""
    return (
        f"{HEALED}{_NAMES[first]} '{saved[first]}' no longer finds it; "
        f"found by {_NAMES[key]} '{saved[key]}'"
    )


class LocatorRecord(BaseModel):
    page: str
    name: str
    locators: dict[str, str]
    strength: Strength
    uses: int = 0
    healed: str = ""
    last_task: str = ""
    updated_at: str = ""

    @property
    def best(self) -> str:
        return best(self.locators)


class LocatorStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def seen(self, page: str, elements: list[tuple[str, dict[str, str]]], task_id: str) -> None:
        """Save what one page read showed: (element name, locators) pairs."""
        now = datetime.now(UTC).isoformat()
        rows: list[tuple[Any, ...]] = []
        for name, raw in elements:
            locs = clean(raw)
            if not locs:
                continue
            rows.append((page, name, json.dumps(locs), strength(locs).value, task_id, now))
        self._db.execute_many(
            "INSERT INTO locators (page, name, locators, strength, uses, healed, last_task,"
            " updated_at) VALUES (?, ?, ?, ?, 0, '', ?, ?)"
            " ON CONFLICT(page, name) DO UPDATE SET locators = excluded.locators,"
            " strength = excluded.strength, last_task = excluded.last_task,"
            " updated_at = excluded.updated_at",
            rows,
        )

    def used(self, page: str, name: str, locators: dict[str, str], task_id: str) -> None:
        self.seen(page, [(name, locators)], task_id)
        self._db.execute(
            "UPDATE locators SET uses = uses + 1 WHERE page = ? AND name = ?", (page, name)
        )

    def healed(self, page: str, name: str, note: str) -> None:
        self._db.execute(
            "UPDATE locators SET healed = ? WHERE page = ? AND name = ?", (note, page, name)
        )

    def all(self, page: str = "") -> list[LocatorRecord]:
        rows = self._db.query(
            "SELECT * FROM locators WHERE (? = '' OR page = ?) ORDER BY page, uses DESC, name",
            (page, page),
        )
        return [
            LocatorRecord.model_validate({**r, "locators": json.loads(str(r["locators"]))})
            for r in rows
        ]

    def weak(self) -> list[LocatorRecord]:
        """Elements Sentinel used that have only a weak locator: ask for test ids."""
        return [r for r in self.all() if r.uses and r.strength is Strength.WEAK]


LOCATORS_LINE = "Locators used: "


def used_line(used: dict[str, dict[str, str]]) -> str:
    """The observation line a replay reads back: argument -> locators."""
    return LOCATORS_LINE + json.dumps(used, ensure_ascii=False, separators=(",", ":"))


def parse_used(observation: str) -> dict[str, dict[str, str]]:
    for line in observation.splitlines():
        if line.startswith(LOCATORS_LINE):
            try:
                data = json.loads(line[len(LOCATORS_LINE) :])
            except ValueError:
                return {}
            if isinstance(data, dict):
                out: dict[str, dict[str, str]] = {}
                for k, v in data.items():  # pyright: ignore[reportUnknownVariableType]
                    if isinstance(v, dict):
                        out[str(k)] = {str(a): str(b) for a, b in v.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
                return out
    return {}
