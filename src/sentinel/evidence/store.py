"""Content-addressed evidence: blobs named by SHA-256, indexed in the project DB."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.ids import new_id
from sentinel.storage.db import Database


class EvidenceItem(BaseModel):
    id: str
    task_id: str
    kind: str
    media_type: str
    sha256: str
    size: int
    tool: str
    note: str
    created_at: str


class EvidenceStore:
    """Writes immutable blobs under ``<root>/<sha[:2]>/<sha>`` and indexes them."""

    def __init__(self, root: Path, db: Database) -> None:
        self._root = root
        self._db = db

    def put(
        self,
        *,
        task_id: str,
        kind: str,
        media_type: str,
        data: bytes,
        tool: str,
        note: str = "",
    ) -> EvidenceItem:
        sha = hashlib.sha256(data).hexdigest()
        path = self.blob_path(sha)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(path)
        item = EvidenceItem(
            id=new_id("ev"),
            task_id=task_id,
            kind=kind,
            media_type=media_type,
            sha256=sha,
            size=len(data),
            tool=tool,
            note=note,
            created_at=datetime.now(UTC).isoformat(),
        )
        self._db.execute(
            "INSERT INTO evidence (id, task_id, kind, media_type, sha256, size, tool, note,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item.id,
                item.task_id,
                item.kind,
                item.media_type,
                item.sha256,
                item.size,
                item.tool,
                item.note,
                item.created_at,
            ),
        )
        return item

    def blob_path(self, sha256: str) -> Path:
        return self._root / sha256[:2] / sha256

    def read(self, item: EvidenceItem) -> bytes:
        data = self.blob_path(item.sha256).read_bytes()
        if hashlib.sha256(data).hexdigest() != item.sha256:
            raise ValueError(f"evidence {item.id} failed its hash check")
        return data

    def for_task(self, task_id: str) -> list[EvidenceItem]:
        rows = self._db.query(
            "SELECT * FROM evidence WHERE task_id = ? ORDER BY created_at", (task_id,)
        )
        return [EvidenceItem.model_validate(r) for r in rows]
