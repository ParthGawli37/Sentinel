"""Port protocols and the data they exchange."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field


class ApprovalDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class ApprovalRequest(BaseModel):
    """An action that needs a human decision before it runs."""

    action: str
    target: str
    permission: str
    reason: str = ""
    # In plain words (ADR-026): what Sentinel wants to do, what it would cause, and
    # where (page address and the element's locator).
    plain: str = ""
    effect: str = ""
    where: str = ""
    detail: str = ""  # what exactly, when the action has parts: the steps, the bugs
    size: str = ""  # how much it is: "8 cases, about 12 min"
    site: str = ""  # the kind of site it is on, in words: "test", "live" or "local"
    # Filled in by the port: what the person said on top of yes or no ("yes, pick a
    # society first").
    added: str = ""


class ProgressEvent(BaseModel):
    """A typed progress event published by a service."""

    kind: str
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict[str, Any])
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


@runtime_checkable
class ApprovalPort(Protocol):
    def request(self, request: ApprovalRequest) -> ApprovalDecision: ...


@runtime_checkable
class InputPort(Protocol):
    def ask(self, question: str) -> str | None: ...


@runtime_checkable
class ProgressSink(Protocol):
    def publish(self, event: ProgressEvent) -> None: ...
