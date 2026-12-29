"""The tool contract (blueprint 3.1): name, input schema, permission, target, handler."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from sentinel.policy.engine import Permission
from sentinel.runtime.cancellation import CancellationToken


@dataclass(frozen=True)
class Artifact:
    """A file-like output that the pipeline stores as evidence."""

    kind: str
    media_type: str
    data: bytes
    note: str = ""


@dataclass
class ToolOutput:
    observation: str
    ok: bool = True
    artifacts: list[Artifact] = field(default_factory=list[Artifact])
    # Called with the stored evidence IDs once evidence is written (e.g. to link a finding).
    on_stored: Callable[[list[str]], None] | None = None


@dataclass
class Toolkit:
    """The tools for one task, plus anything to clean up when the task ends. ``capture``
    takes a picture of the page or phone in use; None while nothing is open."""

    specs: list[ToolSpec]
    closers: list[Callable[[], None]] = field(default_factory=list[Callable[[], None]])
    capture: Callable[[], tuple[str, bytes] | None] | None = None

    def close(self) -> None:
        for close in self.closers:
            close()


@dataclass(frozen=True)
class ToolContext:
    task_id: str
    cancel: CancellationToken


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    permission: Permission
    target: Callable[[Any], str]
    handler: Callable[[Any, ToolContext], ToolOutput]
    # A stronger permission this call needs, with the reason (ADR-024): e.g. a click on
    # a "Delete" button needs Delete, not just Execute. None: ``permission`` is enough.
    risk: Callable[[Any], tuple[Permission, str] | None] | None = None
    # What this call does in plain words, and where (page address, element locator), for
    # the screen and approvals (ADR-026). None: the wording table in ``tools.wording``.
    describe: Callable[[Any], tuple[str, str]] | None = None
    # Keep a picture of the screen with this call although it is no step on the page.
    picture: bool = False
