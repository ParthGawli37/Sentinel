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
