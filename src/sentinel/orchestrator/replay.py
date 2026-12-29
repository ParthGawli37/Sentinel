"""Replay a task's recorded actions without the model: the deterministic re-check.

The model is not asked anything. Each recorded action on the system under test is
sent again, with the same arguments, through the same ``ToolPipeline`` (so policy,
evidence and audit apply exactly as in a normal run; CLAUDE.md rule 4).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sentinel.history.store import HistoryStore, StepRecord
from sentinel.ports.contracts import ProgressEvent, ProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.tools.contract import ToolContext
from sentinel.tools.pipeline import ToolPipeline
from sentinel.workspace.locators import HEALED, parse_used

# Actions that touch the system under test. Bookkeeping tools (record_finding,
# remember, finish, save_test_case, case_result) are never replayed.
REPLAYABLE = frozenset(
    {
        "browser_open",
        "browser_click",
        "browser_type",
        "browser_press",
        "browser_select",
        "browser_hover",
        "browser_double_click",
        "browser_drag",
        "browser_scroll",
        "browser_upload",
        "browser_dialogs",
        "browser_windows",
        "browser_right_click",
        "browser_read",
        "browser_login",
        "http_get",
        "android_launch",
        "android_screen",
        "android_tap",
        "android_type",
        "android_key",
        "android_swipe",
    }
)


@dataclass
class ReplayOutcome:
    completed: bool
    summary: str
    steps: int
    healed: tuple[str, ...] = ()


class Replayer:
    def __init__(
        self, *, pipeline: ToolPipeline, history: HistoryStore, sink: ProgressSink
    ) -> None:
        self._pipeline = pipeline
        self._history = history
        self._sink = sink

    def run(
        self, task_id: str, original: list[StepRecord], *, upto_seq: int | None = None
    ) -> ReplayOutcome:
        ctx = ToolContext(task_id=task_id, cancel=CancellationToken())
        seq = 0
        healed: list[str] = []
        for step in original:
            if upto_seq is not None and step.seq > upto_seq:
                break
            if step.tool not in REPLAYABLE or step.decision == "deny":
                continue
            if _could_not_act(step.observation):
                continue  # it touched nothing then, so there is nothing to repeat
            seq += 1
            args: dict[str, object] = json.loads(step.arguments or "{}")
            used = parse_used(step.observation)
            args["at"] = used  # find the elements again by their saved locators (ADR-030)
            args.setdefault("why", "a recorded step, done again")  # recorded before ADR-049
            obs = self._pipeline.invoke(step.tool, args, ctx)
            healed += [ln for ln in obs.text.splitlines() if ln.startswith(HEALED)]
            self._history.add_step(
                StepRecord(
                    task_id=task_id,
                    seq=seq,
                    tool=step.tool,
                    arguments=step.arguments,
                    decision=obs.decision.value,
                    ok=obs.ok,
                    observation=obs.text,
                    evidence_ids=obs.evidence_ids,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )
            self._sink.publish(
                ProgressEvent(
                    kind="replay.step",
                    message=obs.plain or step.tool.replace("_", " "),
                    data={"task_id": task_id, "ok": obs.ok, "evidence": obs.evidence_ids},
                )
            )
            if step.tool == "browser_login" and not obs.ok:
                continue  # still signed in from before, so there is no login form to fill
            if obs.decision.value == "deny" or _could_not_act(obs.text):
                return ReplayOutcome(
                    False,
                    f"Replay stopped at original step {step.seq}: {obs.text[:200]}",
                    seq,
                    tuple(healed),
                )
        summary = f"Replayed {seq} recorded actions."
        if healed:
            summary += f" {len(healed)} step(s) healed: " + "; ".join(healed)
        return ReplayOutcome(True, summary, seq, tuple(healed))


def _could_not_act(text: str) -> bool:
    """The page no longer matches the recording (element gone, page changed)."""
    return text.startswith(
        ("StalePageError", "UnknownElementError", "TimeoutError", "ClickBlockedError")
    )
