"""KnowledgeService: view and edit what Sentinel learned about an app (ADR-009)."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from sentinel.workspace.knowledge import KnowledgeStore, KnownPage, Note
from sentinel.workspace.profiles import ProjectStore


class Knowledge(BaseModel):
    pages: list[KnownPage]
    notes: list[Note]


class KnowledgeService:
    def __init__(self, home: Path) -> None:
        self._projects = ProjectStore(home)

    def show(self, project_name: str) -> Knowledge:
        project = self._projects.open(project_name)
        try:
            store = KnowledgeStore(project.db)
            return Knowledge(pages=store.pages(), notes=store.notes())
        finally:
            project.close()

    def add_note(self, project_name: str, text: str) -> Note:
        project = self._projects.open(project_name)
        try:
            return KnowledgeStore(project.db).add_note(text, source="user")
        finally:
            project.close()

    def forget(self, project_name: str) -> None:
        project = self._projects.open(project_name)
        try:
            KnowledgeStore(project.db).forget()
        finally:
            project.close()
