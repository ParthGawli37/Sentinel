"""``ToolPipeline.invoke``: the only path from a model decision to the outside world.

validate -> policy (ask via ApprovalPort) -> adapter -> evidence + audit, every call.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from sentinel.core.redact import Redactor
from sentinel.evidence.store import EvidenceStore
from sentinel.policy.audit import AuditLog
from sentinel.policy.engine import Decision, EnvClass, Permission, PolicyEngine
from sentinel.ports.contracts import ApprovalDecision, ApprovalPort, ApprovalRequest
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.tools.registry import ToolRegistry
from sentinel.tools.wording import effect, outcome, plain_call

MAX_OBSERVATION = 8000
_ON_SCREEN = ("browser_", "android_")  # tools that act on a page or a phone

log = logging.getLogger(__name__)

Classifier = Callable[[str], EnvClass]


@dataclass
class Observation:
    tool: str
    ok: bool
    decision: Decision
    text: str
    evidence_ids: list[str] = field(default_factory=list[str])
    plain: str = ""  # what was done, in plain words (ADR-026)
    where: str = ""  # page address and element locator
    outcome: str = ""  # how it went: done, skipped: ..., failed: ...


class ToolPipeline:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        policy: PolicyEngine,
        approvals: ApprovalPort,
        evidence: EvidenceStore,
        audit: AuditLog,
        classify: Classifier,
        redact: Redactor | None = None,
        capture: Callable[[], tuple[str, bytes] | None] | None = None,
    ) -> None:
        self._capture = capture
        self._registry = registry
        self._policy = policy
        self._approvals = approvals
        self._evidence = evidence
        self._audit = audit
        self._classify = classify
        self._redact = redact or Redactor()

    def describe(self, name: str, arguments: dict[str, object]) -> tuple[str, str]:
        """What a call would do, in plain words, and where (ADR-026). Never raises."""
        spec = self._registry.get(name)
        plain = self._redact(plain_call(name, arguments))
        if spec is None or spec.describe is None:
            return plain, ""
        try:
            said, where = spec.describe(spec.input_model.model_validate(arguments))
        except Exception:  # wording must never break a run
            return plain, ""
        return self._redact(said or plain), self._redact(where)

    def invoke(self, name: str, arguments: dict[str, object], ctx: ToolContext) -> Observation:
        spec = self._registry.get(name)
        if spec is None:
            return Observation(
                name, False, Decision.DENY, f"Unknown tool '{name}'.",
                plain=plain_call(name, arguments), outcome="failed: Sentinel has no such step",
            )  # fmt: skip

        # 1. validate
        try:
            args = spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            return Observation(
                name, False, Decision.DENY, f"Invalid arguments: {exc}",
                plain=plain_call(name, arguments),
                outcome="failed: the AI gave this step incomplete details",
            )  # fmt: skip

        # 2. policy
        target = spec.target(args)
        env = self._classify(target)
        permission, why = spec.permission, ""
        risk = spec.risk(args) if spec.risk is not None else None
        if risk is not None:  # e.g. a click that deletes or pays (ADR-024)
            permission, why = risk
        decision = self._policy.decide(permission, env)
        plain, where = self.describe(name, arguments)
        if decision is Decision.ASK:
            answer = self._approvals.request(
                ApprovalRequest(
                    action=name,
                    target=target,
                    permission=permission.value,
                    reason=f"{permission.value} on a {env.value} target"
                    + (f": this {why}" if why else ""),
                    plain=plain,
                    effect=effect(permission.value, why),
                    where=where or target,
                )
            )
            decision = Decision.ALLOW if answer is ApprovalDecision.ALLOW else Decision.DENY
            log.info(
                "Approval for %s on %s (%s): %s",
                name, target, permission.value, decision.value,
            )  # fmt: skip
        if decision is Decision.DENY:
            log.info("Denied %s on %s (%s, %s)%s", name, target, permission.value, env.value,
                     f": {why}" if why else "")  # fmt: skip
            self._record(ctx, spec, target, decision, "denied", permission)
            note = f" This action {why}; a person must allow it." if why else ""
            return Observation(
                name,
                False,
                decision,
                f"Denied: {permission.value} on {target} ({env.value}) is not allowed.{note}",
                plain=plain,
                where=where,
                outcome=outcome(False, "deny", "", permission=permission.value, why=why),
            )

        # 3. adapter
        try:
            output = spec.handler(args, ctx)
        except Exception as exc:
            log.warning("Tool %s on %s raised an error", name, target, exc_info=True)
            output = ToolOutput(observation=f"{type(exc).__name__}: {exc}", ok=False)

        if spec.picture or (not output.ok and name.startswith(_ON_SCREEN)):
            self._add_picture(name, output)

        # 4. evidence + audit, including on failure
        call_record = {
            "tool": name,
            "arguments": args.model_dump(mode="json"),
            "target": target,
            "environment": env.value,
            "decision": decision.value,
            "ok": output.ok,
            "observation": self._redact(output.observation),
        }
        ids = [
            self._evidence.put(
                task_id=ctx.task_id,
                kind="tool_call",
                media_type="application/json",
                data=json.dumps(call_record, indent=2).encode(),
                tool=name,
                note=f"{name} on {target}",
            ).id
        ]
        for art in output.artifacts:
            ids.append(
                self._evidence.put(
                    task_id=ctx.task_id,
                    kind=art.kind,
                    media_type=art.media_type,
                    data=art.data,
                    tool=name,
                    note=art.note,
                ).id
            )
        self._record(ctx, spec, target, decision, "ok" if output.ok else "error", permission)
        log.debug("%s %s on %s -> %s (%s)", ctx.task_id, name, target,
                  "ok" if output.ok else "failed", ", ".join(ids))  # fmt: skip
        if output.on_stored is not None:
            output.on_stored(ids)

        # 5. compact observation for the model
        text = self._redact(output.observation)
        if len(text) > MAX_OBSERVATION:
            text = text[:MAX_OBSERVATION] + "\n[truncated; full output stored as evidence]"
        text += "\nEvidence: " + ", ".join(ids)
        return Observation(
            name, output.ok, decision, text, ids, plain=plain, where=where,
            outcome=outcome(output.ok, decision.value, text),
        )  # fmt: skip

    def _add_picture(self, name: str, output: ToolOutput) -> None:
        """A step that failed raised before it took its picture, and that is the picture a
        person needs most. Taking it never breaks the run."""
        if self._capture is None or any(a.kind == "screenshot" for a in output.artifacts):
            return
        try:
            got = self._capture()
        except Exception:  # the page may be the very thing that broke
            log.warning("No screenshot after %s", name, exc_info=True)
            return
        if got is not None:
            where, shot = got
            note = f"after {name.replace('_', ' ')}{'' if output.ok else ' failed'}: {where}"
            output.artifacts.append(Artifact("screenshot", "image/png", shot, note))

    def _record(
        self,
        ctx: ToolContext,
        spec: ToolSpec,
        target: str,
        decision: Decision,
        outcome: str,
        permission: Permission | None = None,
    ) -> None:
        self._audit.record(
            task_id=ctx.task_id,
            tool=spec.name,
            target=target,
            permission=(permission or spec.permission).value,
            decision=decision.value,
            outcome=outcome,
        )
