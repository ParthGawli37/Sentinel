"""``ToolPipeline.invoke``: the only path from a model decision to the outside world.

validate -> policy (ask via ApprovalPort) -> adapter -> evidence + audit, every call.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from sentinel.core.redact import Redactor
from sentinel.evidence.store import EvidenceStore
from sentinel.policy.audit import AuditLog
from sentinel.policy.engine import Decision, EnvClass, Permission, PolicyEngine
from sentinel.ports.contracts import ApprovalDecision, ApprovalPort, ApprovalRequest
from sentinel.tools.contract import ToolContext, ToolOutput, ToolSpec
from sentinel.tools.registry import ToolRegistry

MAX_OBSERVATION = 4000

Classifier = Callable[[str], EnvClass]


@dataclass
class Observation:
    tool: str
    ok: bool
    decision: Decision
    text: str
    evidence_ids: list[str] = field(default_factory=list[str])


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
    ) -> None:
        self._registry = registry
        self._policy = policy
        self._approvals = approvals
        self._evidence = evidence
        self._audit = audit
        self._classify = classify
        self._redact = redact or Redactor()

    def invoke(self, name: str, arguments: dict[str, object], ctx: ToolContext) -> Observation:
        spec = self._registry.get(name)
        if spec is None:
            return Observation(name, False, Decision.DENY, f"Unknown tool '{name}'.")

        # 1. validate
        try:
            args = spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            return Observation(name, False, Decision.DENY, f"Invalid arguments: {exc}")

        # 2. policy
        target = spec.target(args)
        env = self._classify(target)
        permission, why = spec.permission, ""
        risk = spec.risk(args) if spec.risk is not None else None
        if risk is not None:  # e.g. a click that deletes or pays (ADR-024)
            permission, why = risk
        decision = self._policy.decide(permission, env)
        if decision is Decision.ASK:
            answer = self._approvals.request(
                ApprovalRequest(
                    action=name,
                    target=target,
                    permission=permission.value,
                    reason=f"{permission.value} on a {env.value} target"
                    + (f": this {why}" if why else ""),
                )
            )
            decision = Decision.ALLOW if answer is ApprovalDecision.ALLOW else Decision.DENY
        if decision is Decision.DENY:
            self._record(ctx, spec, target, decision, "denied", permission)
            note = f" This action {why}; a person must allow it." if why else ""
            return Observation(
                name,
                False,
                decision,
                f"Denied: {permission.value} on {target} ({env.value}) is not allowed.{note}",
            )

        # 3. adapter
        try:
            output = spec.handler(args, ctx)
        except Exception as exc:
            output = ToolOutput(observation=f"{type(exc).__name__}: {exc}", ok=False)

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
        if output.on_stored is not None:
            output.on_stored(ids)

        # 5. compact observation for the model
        text = self._redact(output.observation)
        if len(text) > MAX_OBSERVATION:
            text = text[:MAX_OBSERVATION] + "\n[truncated; full output stored as evidence]"
        text += "\nEvidence: " + ", ".join(ids)
        return Observation(name, output.ok, decision, text, ids)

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
