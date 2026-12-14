"""Ports an interface implements, plus headless implementations of each.

Services reach a human only through these protocols (ADR-001, rule 3). Every port has a
headless implementation used in tests and unattended runs.
"""

from sentinel.ports.contracts import (
    ApprovalDecision,
    ApprovalPort,
    ApprovalRequest,
    InputPort,
    ProgressEvent,
    ProgressSink,
)
from sentinel.ports.headless import (
    HeadlessApprovalPort,
    HeadlessInputPort,
    RecordingProgressSink,
)

__all__ = [
    "ApprovalDecision",
    "ApprovalPort",
    "ApprovalRequest",
    "HeadlessApprovalPort",
    "HeadlessInputPort",
    "InputPort",
    "ProgressEvent",
    "ProgressSink",
    "RecordingProgressSink",
]
