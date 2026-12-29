"""Recommendations for the app under test: REC-01, REC-02 ... (ADR-053).

A list of its own, never mixed with bugs. A dropped idea is kept, so that it is not
recommended again.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel

from sentinel.history.cases import Priority
from sentinel.storage.db import Database


class IdeaKind(StrEnum):
    NEW = "new"
    IMPROVE = "improve"


class Proof(BaseModel):
    """What an idea rests on, in words that still make sense later."""

    source: str  # "app", "web", "talk" or "bug"
    text: str
    links: list[str] = []


class Idea(BaseModel):
    number: int = 0
    kind: IdeaKind
    title: str
    module: str  # where: the module or page
    roles: list[str] = []  # whom
    why: str
    how: list[str] = []  # what the user would see and do
    checks: list[str] = []  # how to test it once it is built
    priority: Priority = Priority.MEDIUM
    priority_why: str = ""
    proof: list[Proof] = []
    dropped: bool = False
    created_at: str = ""

    @property
    def code(self) -> str:
        return f"REC-{self.number:02d}"


def rec_numbers(text: str) -> list[int]:
    """The numbers in "REC-01 and 3", in order."""
    return [int(n) for n in re.findall(r"(?:\brec[\s#-]*)?\b0*(\d{1,3})\b", text, re.IGNORECASE)]


class IdeaStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list(self, *, dropped: bool = False) -> list[Idea]:
        """The ideas that count, or with ``dropped`` every one ever recommended."""
        rows = self._db.query("SELECT data FROM ideas ORDER BY number")
        ideas = [Idea.model_validate_json(str(r["data"])) for r in rows]
        return ideas if dropped else [i for i in ideas if not i.dropped]

    def get(self, number: int) -> Idea | None:
        return next((i for i in self.list(dropped=True) if i.number == number), None)

    def add(self, idea: Idea) -> Idea:
        rows = self._db.query("SELECT MAX(number) AS n FROM ideas")
        idea = idea.model_copy(update={"number": int(rows[0]["n"] or 0) + 1, "created_at": _now()})
        self.save(idea)
        return idea

    def save(self, idea: Idea) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO ideas (number, data) VALUES (?, ?)",
            (idea.number, idea.model_dump_json()),
        )


def _now() -> str:
    return datetime.now(UTC).isoformat()
