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


class Workflow(BaseModel):
    """How people use one module or page of the app, written down while exploring."""

    module: str
    url: str = ""
    purpose: str = ""
    steps: list[str] = []
    tabs: list[str] = []
    fields: list[str] = []
    actions: list[str] = []
    task_id: str = ""
    updated_at: str = ""

    def markdown(self) -> str:
        lines = [f"## {self.module}", ""]
        if self.url:
            lines.append(f"- Page: {self.url}")
        if self.purpose:
            lines.append(f"- Used for: {self.purpose}")
        for title, items in (
            ("Tabs and sub-pages", self.tabs),
            ("Fields and filters", self.fields),
            ("Buttons and actions", self.actions),
        ):
            if items:
                lines.append(f"- {title}: {', '.join(items)}")
        if self.steps:
            lines += ["", "Daily workflow:"]
            lines += [f"{i}. {step}" for i, step in enumerate(self.steps, 1)]
        return "\n".join(lines)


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

    def save_workflow(self, flow: Workflow) -> Workflow:
        """Add or replace the workflow of one module (the module name is the key)."""
        flow = flow.model_copy(update={"updated_at": datetime.now(UTC).isoformat()})
        self._db.execute(
            "INSERT OR REPLACE INTO workflows (module, url, purpose, steps, tabs, fields,"
            " actions, task_id, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                flow.module.strip(),
                flow.url,
                flow.purpose,
                json.dumps(flow.steps),
                json.dumps(flow.tabs),
                json.dumps(flow.fields),
                json.dumps(flow.actions),
                flow.task_id,
                flow.updated_at,
            ),
        )
        return flow

    def workflows(self) -> list[Workflow]:
        rows = self._db.query("SELECT * FROM workflows ORDER BY updated_at, module")
        lists = ("steps", "tabs", "fields", "actions")
        return [
            Workflow.model_validate({**r, **{k: json.loads(str(r[k])) for k in lists}})
            for r in rows
        ]

    def workflows_markdown(self, project: str) -> str:
        flows = self.workflows()
        head = [f"# Workflows of {project}", "", f"{len(flows)} module(s) documented.", ""]
        return "\n".join(head + [f.markdown() + "\n" for f in flows])

    def forget(self) -> None:
        self._db.execute("DELETE FROM pages")
        self._db.execute("DELETE FROM notes")
        self._db.execute("DELETE FROM workflows")

    def prompt_context(self, limit: int = 25) -> str:
        """A compact summary for the model's system prompt."""
        pages = sorted(self.pages(), key=lambda p: p.last_seen, reverse=True)[:limit]
        notes = self.notes()
        flows = self.workflows()
        if not pages and not notes and not flows:
            return "Nothing yet; this is the first run on this app."
        lines: list[str] = []
        if flows:
            lines.append("Workflows already documented (module | page | steps):")
            lines.extend(f"- {f.module} | {f.url} | {len(f.steps)} steps" for f in flows)
        if pages:
            lines.append("Pages seen before (url | title | visits):")
            lines.extend(f"- {p.url} | {p.title} | {p.visits}" for p in pages)
        if notes:
            lines.append("Notes from the user and earlier runs:")
            lines.extend(f"- {n.text}" for n in notes[-15:])
        return "\n".join(lines)
