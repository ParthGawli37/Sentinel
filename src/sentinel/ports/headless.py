"""Headless port implementations for tests and unattended runs."""

from __future__ import annotations

from collections.abc import Callable

from sentinel.ports.contracts import (
    ApprovalDecision,
    ApprovalRequest,
    ProgressEvent,
)


class HeadlessApprovalPort:
    """Denies everything unless a pre-granted rule allows it.

    A headless run never waits for a human: anything not covered by a grant is denied.
    """

    def __init__(self, grant: Callable[[ApprovalRequest], bool] | None = None) -> None:
        self._grant = grant
        self.requests: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.requests.append(request)
        if self._grant is not None and self._grant(request):
            return ApprovalDecision.ALLOW
        return ApprovalDecision.DENY


class HeadlessInputPort:
    """Answers questions from a fixed script; returns None when it has no answer."""

    def __init__(self, answers: dict[str, str] | None = None) -> None:
        self._answers = answers or {}
        self.questions: list[str] = []

    def ask(self, question: str) -> str | None:
        self.questions.append(question)
        return self._answers.get(question)


class RecordingProgressSink:
    """Keeps every published event in memory."""

    def __init__(self) -> None:
        self.events: list[ProgressEvent] = []

    def publish(self, event: ProgressEvent) -> None:
        self.events.append(event)
