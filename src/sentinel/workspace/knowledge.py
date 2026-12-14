"""What Sentinel has learned about an app, reused on later runs (ADR-009)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from pydantic import BaseModel

from sentinel.storage.db import Database


class KnownPage(BaseModel):
    url: str
    title: str
    first_seen: str
    last_seen: str
    last_task: str
    visits: int
    elements: list[str]


class Note(BaseModel):
    seq: int
    text: str
    source: str
    created_at: str


class KnowledgeStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record_page(self, *, url: str, title: str, task_id: str, elements: list[str]) -> None:
        now = datetime.now(UTC).isoformat()
        rows = self._db.query("SELECT visits, first_seen FROM pages WHERE url = ?", (url,))
        visits = int(str(rows[0]["visits"])) + 1 if rows else 1
        first = str(rows[0]["first_seen"]) if rows else now
        self._db.execute(
            "INSERT OR REPLACE INTO pages (url, title, first_seen, last_seen, last_task, visits,"
            " elements) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (url, title, first, now, task_id, visits, json.dumps(elements[:40])),
        )

    def pages(self) -> list[KnownPage]:
        rows = self._db.query("SELECT * FROM pages ORDER BY url")
        return [
            KnownPage.model_validate({**r, "elements": json.loads(str(r["elements"]))})
            for r in rows
        ]

    def add_note(self, text: str, source: str = "user") -> Note:
        self._db.execute(
            "INSERT INTO notes (text, source, created_at) VALUES (?, ?, ?)",
            (text, source, datetime.now(UTC).isoformat()),
        )
        return self.notes()[-1]

    def notes(self) -> list[Note]:
        return [Note.model_validate(r) for r in self._db.query("SELECT * FROM notes ORDER BY seq")]

    def forget(self) -> None:
        self._db.execute("DELETE FROM pages")
        self._db.execute("DELETE FROM notes")

    def prompt_context(self, limit: int = 25) -> str:
        """A compact summary for the model's system prompt."""
        pages = sorted(self.pages(), key=lambda p: p.last_seen, reverse=True)[:limit]
        notes = self.notes()
        if not pages and not notes:
            return "Nothing yet; this is the first run on this app."
        lines: list[str] = []
        if pages:
            lines.append("Pages seen before (url | title | visits):")
            lines.extend(f"- {p.url} | {p.title} | {p.visits}" for p in pages)
        if notes:
            lines.append("Notes from the user and earlier runs:")
            lines.extend(f"- {n.text}" for n in notes[-15:])
        return "\n".join(lines)
