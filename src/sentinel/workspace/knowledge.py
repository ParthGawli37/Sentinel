"""What Sentinel has learned about an app, reused on later runs (ADR-009)."""

from __future__ import annotations

import json
import re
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
    roles: list[str] = []  # whom: roles that use it (ADR-033)
    rules: list[str] = []  # required fields, limits and messages seen
    handoffs: list[str] = []  # whose work this becomes next, and where they see it (ADR-056)
    usage: list[str] = []  # one line per role: "Tenant: when, what for, how"
    task_id: str = ""
    updated_at: str = ""

    def markdown(self) -> str:
        lines = [f"## {self.module}", ""]
        if self.url:
            lines.append(f"- Page: {self.url}")
        if self.purpose:
            lines.append(f"- Used for: {self.purpose}")
        for title, items in (
            ("Used by", self.roles),
            ("Tabs and sub-pages", self.tabs),
            ("Fields and filters", self.fields),
            ("Buttons and actions", self.actions),
            ("Rules seen", self.rules),
            ("What happens next, and for whom", self.handoffs),
            ("How each role uses it", self.usage),
        ):
            if items:
                lines.append(f"- {title}: {', '.join(items)}")
        if self.steps:
            lines += ["", "Daily workflow:"]
            lines += [f"{i}. {step}" for i, step in enumerate(self.steps, 1)]
        return "\n".join(lines)


class NavStatus:
    PENDING = "pending"
    DONE = "done"
    SKIPPED = "skipped"


ENDS_SESSION = "ends the session"  # the note of a menu item that is never opened
# Menu items that end the session or leave the app: never explored.
_LEAVE = re.compile(r"^(log ?out|sign ?out|log off|exit)$", re.IGNORECASE)


class NavItem(BaseModel):
    """One entry of the app's navigation, in the order the app shows it (ADR-016)."""

    seq: int = 0
    label: str
    parent: str = ""
    url: str = ""
    status: str = NavStatus.PENDING
    note: str = ""
    task_id: str = ""

    @property
    def path(self) -> str:
        return f"{self.parent} > {self.label}" if self.parent else self.label

    def mark(self) -> str:
        return {NavStatus.DONE: "[x]", NavStatus.SKIPPED: "[-]"}.get(self.status, "[ ]")


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def matches(item: NavItem, words: list[str]) -> bool:
    """True when any of the words is part of the item's label or its parent's."""
    path = item.path.lower()
    return not words or any(w in path for w in words)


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

    def record_api_hosts(self, page_url: str, hosts: list[str]) -> None:
        """Hosts the app's own pages call (its API), with a page that called them."""
        now = datetime.now(UTC).isoformat()
        for host in hosts:
            self._db.execute(
                "INSERT OR REPLACE INTO api_hosts (host, page, updated_at) VALUES (?, ?, ?)",
                (host.lower(), page_url, now),
            )

    def api_page(self, host: str) -> str:
        """A page of the app that called ``host``, or ""."""
        rows = self._db.query("SELECT page FROM api_hosts WHERE host = ?", (host.lower(),))
        return str(rows[0]["page"]) if rows else ""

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
        """Add or replace the workflow of one module (the module name is the key). The
        roles that use it add up: a module saved again by another role keeps both, with
        how each of them uses it."""
        old = next((f for f in self.workflows() if _key(f.module) == _key(flow.module)), None)
        roles = list(dict.fromkeys([*(old.roles if old else []), *flow.roles]))
        usage = {_key(u.partition(":")[0]): u for u in [*(old.usage if old else []), *flow.usage]}
        # Each role sees another part of what happens next: the newest eight are kept.
        handoffs = list(dict.fromkeys([*flow.handoffs, *(old.handoffs if old else [])]))[:8]
        flow = flow.model_copy(
            update={
                "updated_at": datetime.now(UTC).isoformat(),
                "roles": roles,
                "usage": list(usage.values()),
                "handoffs": handoffs,
            }
        )
        self._db.execute(
            "INSERT OR REPLACE INTO workflows (module, url, purpose, steps, tabs, fields,"
            " actions, task_id, updated_at, roles, rules, handoffs, usage)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                json.dumps(flow.roles),
                json.dumps(flow.rules),
                json.dumps(flow.handoffs),
                json.dumps(flow.usage),
            ),
        )
        return flow

    def workflows(self) -> list[Workflow]:
        """In navigation-map order when there is a map; others after, oldest first."""
        rows = self._db.query("SELECT * FROM workflows ORDER BY updated_at, module")
        lists = ("steps", "tabs", "fields", "actions", "roles", "rules", "handoffs", "usage")
        flows = [
            Workflow.model_validate({**r, **{k: json.loads(str(r[k])) for k in lists}})
            for r in rows
        ]
        order: dict[str, int] = {}
        for item in self.navigation():
            order.setdefault(_key(item.path), item.seq)
            order.setdefault(_key(item.label), item.seq)
        last = len(order) + 1
        return sorted(flows, key=lambda f: order.get(_key(f.module), last))

    # -- navigation map ----------------------------------------------------------------
    def save_navigation(self, items: list[NavItem]) -> list[NavItem]:
        """Replace the map. Each parent is followed by its sub-menu items, so one module
        is finished before the next starts. Items already done or skipped keep that."""
        old = {_key(i.path): i for i in self.navigation()}
        tops: list[NavItem] = []
        children: dict[str, list[NavItem]] = {}
        seen: set[str] = set()
        for item in items:
            label, parent = item.label.strip(), item.parent.strip()
            if not label or _key(f"{parent} > {label}" if parent else label) in seen:
                continue
            item = item.model_copy(update={"label": label, "parent": parent})
            seen.add(_key(item.path))
            if parent:
                if _key(parent) not in seen:  # a sub-menu whose parent was not listed
                    seen.add(_key(parent))
                    tops.append(NavItem(label=parent))
                children.setdefault(_key(parent), []).append(item)
            else:
                tops.append(item)
        ordered = [x for top in tops for x in (top, *children.get(_key(top.label), []))]
        now = datetime.now(UTC).isoformat()
        self._db.execute("DELETE FROM nav_items")
        for seq, item in enumerate(ordered, 1):
            before = old.get(_key(item.path))
            status, note = (before.status, before.note) if before else (NavStatus.PENDING, "")
            if status == NavStatus.PENDING and _LEAVE.match(item.label):
                status, note = NavStatus.SKIPPED, ENDS_SESSION
            self._db.execute(
                "INSERT INTO nav_items (seq, label, parent, url, status, note, task_id,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (seq, item.label, item.parent, item.url, status, note,
                 before.task_id if before else "", now),
            )  # fmt: skip
        return self.navigation()

    def navigation(self) -> list[NavItem]:
        rows = self._db.query("SELECT * FROM nav_items ORDER BY seq")
        return [NavItem.model_validate(r) for r in rows]

    def next_item(self, words: list[str] | None = None) -> NavItem | None:
        """The first item not explored yet (among those matching ``words``)."""
        for item in self.navigation():
            if item.status == NavStatus.PENDING and matches(item, words or []):
                return item
        return None

    def tick(
        self, name: str, status: str = NavStatus.DONE, note: str = "", task_id: str = ""
    ) -> NavItem | None:
        """Mark the item called ``name`` ("Parent > Item" or just "Item"); an item still
        pending wins over one already ticked."""
        want = _key(name)
        found = [i for i in self.navigation() if want in (_key(i.path), _key(i.label))]
        found.sort(key=lambda i: i.status != NavStatus.PENDING)
        if not found:
            return None
        item = found[0]
        self._db.execute(
            "UPDATE nav_items SET status = ?, note = ?, task_id = ?, updated_at = ? WHERE seq = ?",
            (status, note, task_id, datetime.now(UTC).isoformat(), item.seq),
        )
        return item.model_copy(update={"status": status, "note": note})

    def restart_navigation(self, words: list[str] | None = None) -> None:
        """Explore the map again from the top, or only the items that match ``words``
        (skipped exits stay skipped)."""
        for item in self.navigation():
            if item.note != ENDS_SESSION and matches(item, words or []):
                self._db.execute(
                    "UPDATE nav_items SET status = ?, note = '' WHERE seq = ?",
                    (NavStatus.PENDING, item.seq),
                )

    def progress(self) -> tuple[int, int]:
        """(items done or skipped, all items) of the navigation map."""
        items = self.navigation()
        return sum(i.status != NavStatus.PENDING for i in items), len(items)

    def navigation_lines(self, limit: int = 80) -> list[str]:
        lines: list[str] = []
        for i in self.navigation()[:limit]:
            indent = "    " if i.parent else ""
            note = f" ({i.note})" if i.note else ""
            lines.append(f"{indent}{i.mark()} {i.seq}. {i.label}{note}")
        return lines

    def workflows_markdown(self, project: str) -> str:
        flows = self.workflows()
        head = [f"# Workflows of {project}", "", f"{len(flows)} module(s) documented.", ""]
        nav = self.navigation_lines(200)
        if nav:
            done, total = self.progress()
            head += [f"## Navigation map ({done} of {total} explored)", "", "```", *nav, "```", ""]
        return "\n".join(head + [f.markdown() + "\n" for f in flows])

    def forget(self) -> None:
        self._db.execute("DELETE FROM pages")
        self._db.execute("DELETE FROM notes")
        self._db.execute("DELETE FROM workflows")
        self._db.execute("DELETE FROM nav_items")
        self._db.execute("DELETE FROM locators")  # the locator map (ADR-030)

    def prompt_context(self, limit: int = 25) -> str:
        """A compact summary for the model's system prompt."""
        pages = sorted(self.pages(), key=lambda p: p.last_seen, reverse=True)[:limit]
        notes = self.notes()
        flows = self.workflows()
        nav = self.navigation_lines(60)
        if not pages and not notes and not flows and not nav:
            return "Nothing yet; this is the first run on this app."
        lines: list[str] = []
        if nav:
            done, total = self.progress()
            lines.append(
                f"Navigation map, in the app's order ({done} of {total} explored;"
                " [x] done, [-] skipped, [ ] not yet):"
            )
            lines.extend(nav)
        if flows:
            lines.append("Workflows already documented (module | page | steps):")
            lines.extend(f"- {f.module} | {f.url} | {len(f.steps)} steps" for f in flows)
            if passed := [f"- {f.module}: {h}" for f in flows for h in f.handoffs][:40]:
                lines.append("What one person's work sets off for another:")
                lines.extend(passed)
            if used := [f"- {f.module}: {u}" for f in flows for u in f.usage][:60]:
                lines.append("Who uses what, when and why:")
                lines.extend(used)
        if pages:
            lines.append("Pages seen before (url | title | visits):")
            lines.extend(f"- {p.url} | {p.title} | {p.visits}" for p in pages)
        if notes:
            lines.append("Notes from the user and earlier runs:")
            lines.extend(f"- {n.text}" for n in notes[-15:])
        return "\n".join(lines)
