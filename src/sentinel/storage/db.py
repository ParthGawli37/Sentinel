"""SQLite access for one project database (tasks, steps, evidence index, audit).

Week-one slice uses the standard-library ``sqlite3`` module; SQLAlchemy and Alembic
replace this module when migrations are needed (see docs/plan-week1.md deviations).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    instruction TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    plan TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS steps (
    task_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    decision TEXT NOT NULL,
    ok INTEGER NOT NULL,
    observation TEXT NOT NULL,
    evidence_ids TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, seq)
);
CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    media_type TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    tool TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    title TEXT NOT NULL,
    severity TEXT NOT NULL,
    description TEXT NOT NULL,
    expected TEXT NOT NULL,
    actual TEXT NOT NULL,
    url TEXT NOT NULL,
    evidence_ids TEXT NOT NULL,
    status TEXT NOT NULL,
    status_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    url TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    last_task TEXT NOT NULL,
    visits INTEGER NOT NULL,
    elements TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY,
    instruction TEXT NOT NULL,
    every_minutes INTEGER NOT NULL,
    grants TEXT NOT NULL,
    max_steps INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    next_run TEXT NOT NULL,
    last_task TEXT NOT NULL DEFAULT '',
    last_status TEXT NOT NULL DEFAULT '',
    failures INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS test_cases (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    title TEXT NOT NULL,
    area TEXT NOT NULL,
    scenario TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL,
    preconditions TEXT NOT NULL,
    steps TEXT NOT NULL,
    expected TEXT NOT NULL,
    data TEXT NOT NULL,
    status TEXT NOT NULL,
    source_task TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS case_runs (
    id TEXT PRIMARY KEY,
    batch TEXT NOT NULL,
    case_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL,
    actual TEXT NOT NULL,
    evidence_ids TEXT NOT NULL,
    recheck TEXT NOT NULL DEFAULT '',
    recheck_task TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS talk_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    text TEXT NOT NULL,
    state TEXT NOT NULL,
    message INTEGER NOT NULL,
    said TEXT NOT NULL,
    created_at TEXT NOT NULL,
    ended INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS talk_read (
    id INTEGER PRIMARY KEY,
    seq INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ideas (
    number INTEGER PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    kind TEXT NOT NULL,
    version INTEGER NOT NULL,
    path TEXT NOT NULL,
    change TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (kind, version)
);
CREATE TABLE IF NOT EXISTS workflows (
    module TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    purpose TEXT NOT NULL,
    steps TEXT NOT NULL,
    tabs TEXT NOT NULL,
    fields TEXT NOT NULL,
    actions TEXT NOT NULL,
    task_id TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS locators (
    page TEXT NOT NULL,
    name TEXT NOT NULL,
    locators TEXT NOT NULL,
    strength TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0,
    healed TEXT NOT NULL DEFAULT '',
    last_task TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (page, name)
);
CREATE TABLE IF NOT EXISTS nav_items (
    seq INTEGER PRIMARY KEY,
    label TEXT NOT NULL,
    parent TEXT NOT NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL,
    task_id TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_hosts (
    host TEXT PRIMARY KEY,
    page TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS suites (
    name TEXT NOT NULL,
    key TEXT PRIMARY KEY,
    cases TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS suite_runs (
    batch TEXT PRIMARY KEY,
    suite TEXT NOT NULL,
    scope TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_runs (
    task_id TEXT PRIMARY KEY,
    suite TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auto_jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    target TEXT NOT NULL,
    permission TEXT NOT NULL,
    decision TEXT NOT NULL,
    outcome TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

# Columns added after a table first shipped: (table, column, definition). Older project
# databases get them on open; new ones already have them from SCHEMA.
ADDED_COLUMNS = [
    ("test_cases", "scenario", "TEXT NOT NULL DEFAULT ''"),
    ("test_cases", "ref", "TEXT NOT NULL DEFAULT ''"),
    ("test_cases", "role", "TEXT NOT NULL DEFAULT ''"),  # the role login it runs as
    ("workflows", "roles", "TEXT NOT NULL DEFAULT '[]'"),  # ADR-033: whom
    ("workflows", "rules", "TEXT NOT NULL DEFAULT '[]'"),  # rules and messages seen
    ("workflows", "handoffs", "TEXT NOT NULL DEFAULT '[]'"),  # ADR-056: who acts next
    ("workflows", "usage", "TEXT NOT NULL DEFAULT '[]'"),  # when, why and how, per role
    ("findings", "number", "INTEGER NOT NULL DEFAULT 0"),  # ADR-044: BUG-01
    ("findings", "same_as", "TEXT NOT NULL DEFAULT ''"),  # the first record of the same bug
]


class Database:
    """A thread-safe wrapper around one SQLite file."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        for table, column, definition in ADDED_COLUMNS:
            have = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in have:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    @contextmanager
    def _cursor(self) -> Generator[sqlite3.Cursor]:
        with self._lock, self._conn:
            yield self._conn.cursor()

    def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        with self._cursor() as cur:
            cur.execute(sql, params)

    def execute_many(self, sql: str, rows: Sequence[Sequence[Any]]) -> None:
        """One statement for many rows, in one transaction."""
        if not rows:
            return
        with self._cursor() as cur:
            cur.executemany(sql, rows)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            rows: list[sqlite3.Row] = cur.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self._conn.close()
