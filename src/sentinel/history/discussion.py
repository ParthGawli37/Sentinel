"""What was agreed while talking, kept as short notes, and the documents written from them
(ADR-052).

A note keeps the message it came from. Notes are never deleted: a corrected or forgotten one
only stops counting, so that reading the same talk again cannot bring it back.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel

from sentinel.history.cases import ChatMessage
from sentinel.storage.db import Database


class Topic(StrEnum):
    SCHEDULE = "schedule"
    IN_SCOPE = "in_scope"
    OUT_OF_SCOPE = "out_of_scope"
    RISK = "risk"
    APPROVER = "approver"
    TESTER = "tester"
    ENTRY = "entry"
    EXIT = "exit"
    ENVIRONMENT = "environment"
    DATA = "data"
    DECISION = "decision"
    USERS = "users"  # who uses the app and what they come for (ADR-056)
    RESULT = "result"  # something said about results: compared with the records, never used


LABELS = {
    Topic.SCHEDULE: "dates",
    Topic.IN_SCOPE: "in scope",
    Topic.OUT_OF_SCOPE: "not in scope",
    Topic.RISK: "risk",
    Topic.APPROVER: "approves",
    Topic.TESTER: "tests",
    Topic.ENTRY: "before testing starts",
    Topic.EXIT: "must pass before release",
    Topic.ENVIRONMENT: "test environment",
    Topic.DATA: "test data",
    Topic.DECISION: "decided",
    Topic.USERS: "who uses the app",
    Topic.RESULT: "you said",
}


class NoteState(StrEnum):
    ACTIVE = "active"
    REPLACED = "replaced"
    FORGOTTEN = "forgotten"


class TalkNote(BaseModel):
    id: int
    topic: Topic
    text: str
    state: NoteState = NoteState.ACTIVE
    message: int = 0  # the chat message it came from
    said: str = ""  # that message, in the person's own words
    created_at: str = ""  # when it was said

    @property
    def line(self) -> str:
        return f"{LABELS[self.topic]}: {self.text}"


class DocumentVersion(BaseModel):
    kind: str
    version: int
    path: str
    change: str
    created_at: str


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _same(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


class DiscussionStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    # -- notes ------------------------------------------------------------------------
    def notes(self, *, active: bool = True) -> list[TalkNote]:
        rows = self._db.query("SELECT * FROM talk_notes ORDER BY id")
        notes = [TalkNote.model_validate(r) for r in rows]
        return [n for n in notes if n.state is NoteState.ACTIVE] if active else notes

    def add(self, topic: Topic, text: str, message: ChatMessage) -> TalkNote | None:
        """The new note, or None when it is already known, was taken back since, or came
        from a message whose note on this topic was corrected."""
        text = " ".join(text.split()).strip(" .;")[:300]
        if not text:
            return None
        for n in self.notes(active=False):
            if n.topic is not topic:
                continue
            if n.state is NoteState.ACTIVE and _same(n.text) == _same(text):
                return None
            if n.state is not NoteState.ACTIVE and (
                n.message == message.seq
                or (_same(n.text) == _same(text) and message.seq <= self._ended(n.id))
            ):
                return None
        self._db.execute(
            "INSERT INTO talk_notes (topic, text, state, message, said, created_at, ended) "
            "VALUES (?, ?, ?, ?, ?, ?, 0)",
            (topic.value, text, NoteState.ACTIVE.value, message.seq, message.text[:500],
             message.created_at),
        )  # fmt: skip
        return self.notes()[-1]

    def end(self, note_id: int, state: NoteState, message: int) -> TalkNote | None:
        """Stop counting a note; ``message`` is the chat message that said so."""
        note = next((n for n in self.notes() if n.id == note_id), None)
        if note is not None:
            self._db.execute(
                "UPDATE talk_notes SET state = ?, ended = ? WHERE id = ?",
                (state.value, message, note_id),
            )
        return note

    def _ended(self, note_id: int) -> int:
        rows = self._db.query("SELECT ended FROM talk_notes WHERE id = ?", (note_id,))
        return int(rows[0]["ended"]) if rows else 0

    def people(self) -> str:
        """Who uses the app, as the person told it, for the prompts of a run; "" if unsaid."""
        said = [f"- {n.text}" for n in self.notes() if n.topic is Topic.USERS]
        return "\n".join(["Who uses this app, as the tester told it:", *said]) if said else ""

    # -- the talk itself ----------------------------------------------------------------
    def talk(self, after: int = 0) -> list[ChatMessage]:
        """Every message of every chat of this project, oldest first."""
        rows = self._db.query("SELECT * FROM chat_messages WHERE seq > ? ORDER BY seq", (after,))
        return [ChatMessage.model_validate(r) for r in rows]

    def last_message(self) -> int:
        rows = self._db.query("SELECT MAX(seq) AS seq FROM chat_messages")
        return int(rows[0]["seq"] or 0)

    def read_up_to(self) -> int:
        """The last message that was read for notes."""
        rows = self._db.query("SELECT seq FROM talk_read")
        return int(rows[0]["seq"]) if rows else 0

    def mark_read(self, seq: int) -> None:
        self._db.execute("INSERT OR REPLACE INTO talk_read (id, seq) VALUES (1, ?)", (seq,))

    # -- documents ----------------------------------------------------------------------
    def documents(self, kind: str) -> list[DocumentVersion]:
        rows = self._db.query("SELECT * FROM documents WHERE kind = ? ORDER BY version", (kind,))
        return [DocumentVersion.model_validate(r) for r in rows]

    def add_document(self, kind: str, version: int, path: str, change: str) -> DocumentVersion:
        doc = DocumentVersion(
            kind=kind, version=version, path=path, change=change, created_at=_now()
        )
        self._db.execute(
            "INSERT INTO documents (kind, version, path, change, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (kind, version, path, change, doc.created_at),
        )
        return doc
