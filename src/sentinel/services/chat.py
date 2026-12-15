"""ChatService: talk to Sentinel about one project, turn by turn (ADR-012).

A chat turn never acts on its own. Questions are answered from stored records (runs,
findings, test cases, QA results, knowledge). When the person asks for work, the
model proposes it as JSON; a person confirms it through ``ApprovalPort``; then the
existing services do it in the single agent loop. Slash commands skip the model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from sentinel.core.errors import NotFoundError, ProviderError, SentinelError
from sentinel.core.ids import new_id
from sentinel.history.cases import CaseStatus, CaseStore, ChatMessage
from sentinel.history.store import HistoryStore
from sentinel.llm.client import LLMClient
from sentinel.llm.types import Message
from sentinel.policy.engine import Permission
from sentinel.ports.contracts import (
    ApprovalDecision,
    ApprovalPort,
    ApprovalRequest,
    ProgressSink,
)
from sentinel.reporting.findings import FindingStore, Verification
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.qa import QAService
from sentinel.services.reports import FindingsService, ReportService
from sentinel.services.tasks import TaskService
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project, ProjectStore

SYSTEM_PROMPT = """You are Sentinel, a QA assistant in a terminal chat about one project.
Answer only from the records below and the conversation. If the records do not say,
say you do not know and suggest a command or task that would find out. Keep answers
short and plain. Quote IDs (task_..., fd_..., TC-..) exactly.

Reply with ONE JSON object and nothing else:
- {{"type": "answer", "text": "..."}} to answer or explain.
- {{"type": "task", "instruction": "...", "why": "..."}} when the person asks you to
  test, check, open or look at something in the app. Write a complete instruction.
- {{"type": "qa", "area": "...", "why": "..."}} when they ask for test cases or a full
  QA pass of an area.
- {{"type": "recheck", "finding": "fd_...", "why": "..."}} to re-check a finding.
Nothing runs until the person confirms, so propose freely.

Project: {project}
Targets:
{targets}

Recent runs (newest first):
{runs}

Findings:
{findings}

Test cases:
{cases}

Latest QA run:
{qa}

Steps of the latest run:
{steps}

What Sentinel knows about the app:
{knowledge}"""

HELP = """Ask anything about this project, or ask Sentinel to test something.
Commands:
  /status             recent runs
  /findings           findings and their status
  /verify ID          mark a finding verified (/reject ID to reject it)
  /report [TASK]      build a run report (default: the latest run)
  /summary            project summary page
  /cases              test cases
  /approve IDS|all    approve draft test cases
  /run TEXT           run a task now
  /qa AREA            full QA workflow for an area
  /recheck ID         replay a finding's run without the model
  /models             model routes
  /help, /exit"""

Kind = Literal["answer", "task", "qa", "recheck", "command", "exit", "error"]


class Intent(BaseModel):
    type: Literal["answer", "task", "qa", "recheck"]
    text: str = ""
    instruction: str = ""
    area: str = ""
    finding: str = ""
    why: str = ""


class ChatReply(BaseModel):
    kind: Kind
    text: str
    task_id: str | None = None
    report: str | None = None
    ran: bool = False


class ChatSession(BaseModel):
    id: str
    project: str
    history: list[ChatMessage]


LlmFactory = Callable[[ProgressSink], LLMClient]
_JSON = re.compile(r"\{.*\}", re.DOTALL)


class ChatService:
    def __init__(
        self,
        home: Path,
        *,
        llm: LlmFactory,
        tasks: TaskService,
        qa: QAService,
        findings: FindingsService,
        reports: ReportService,
        routes: Callable[[], dict[str, list[str]]] = dict,
    ) -> None:
        self._projects = ProjectStore(home)
        self._llm = llm
        self._tasks = tasks
        self._qa = qa
        self._findings = findings
        self._reports = reports
        self._routes = routes

    # -- sessions ------------------------------------------------------------------
    def start(self, project_name: str, *, resume: bool = False) -> ChatSession:
        """A new session, or the last one (with its history) when ``resume``."""

        def open_(p: Project) -> ChatSession:
            store = CaseStore(p.db)
            sid = store.last_session() if resume else ""
            history = store.messages(sid) if sid else []
            return ChatSession(id=sid or new_id("chat"), project=p.profile.name, history=history)

        return self._with(project_name, open_)

    # -- one turn ------------------------------------------------------------------
    def turn(
        self,
        session: ChatSession,
        text: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
    ) -> ChatReply:
        text = text.strip()
        if not text:
            return ChatReply(kind="command", text="Type a question, a request or /help.")
        self._save(session, "user", text)
        grants = list(grants)
        try:
            if text.startswith("/"):
                reply = self._command(session, text, approvals, sink, grants, cancel)
            else:
                reply = self._ask(session, text, approvals, sink, grants, cancel)
        except SentinelError as exc:
            reply = ChatReply(kind="error", text=str(exc))
        if reply.kind != "exit":
            self._save(session, "sentinel", reply.text)
        return reply

    def _ask(
        self,
        session: ChatSession,
        text: str,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken | None,
    ) -> ChatReply:
        history = self._with(session.project, lambda p: CaseStore(p.db).messages(session.id, 20))
        messages = [Message(role="system", content=self.context(session.project))]
        for m in history[:-1]:  # the last one is this turn's text
            role: Literal["user", "assistant"] = "user" if m.role == "user" else "assistant"
            messages.append(Message(role=role, content=m.text))
        messages.append(Message(role="user", content=text))
        try:
            raw = self._llm(sink).complete(messages, []).message.content
        except ProviderError as exc:
            return ChatReply(kind="error", text=f"The model is not reachable: {exc}")
        intent = parse_intent(raw)
        if intent.type == "answer":
            return ChatReply(kind="answer", text=intent.text or "(no answer)")
        return self._act(session, intent, approvals, sink, grants, cancel)

    def _act(
        self,
        session: ChatSession,
        intent: Intent,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken | None,
    ) -> ChatReply:
        what = {
            "task": ("run this task", intent.instruction),
            "qa": ("design test cases (then you approve them) for", intent.area),
            "recheck": ("re-check this finding without the model", intent.finding),
        }[intent.type]
        if not what[1].strip():
            return ChatReply(kind="answer", text="I could not tell what to do. Try /help.")
        answer = approvals.request(
            ApprovalRequest(
                action=what[0],
                target=what[1],
                permission="review",
                reason=intent.why or "proposed in chat",
            )
        )
        if answer is not ApprovalDecision.ALLOW:
            return ChatReply(kind=intent.type, text="OK, not running it.")
        if intent.type == "task":
            return self._run_task(session, intent.instruction, approvals, sink, grants, cancel)
        if intent.type == "qa":
            return self._run_qa(session, intent.area, approvals, sink, grants, cancel)
        return self._recheck(session, intent.finding, approvals, sink, grants)

    # -- actions -------------------------------------------------------------------
    def _run_task(
        self,
        session: ChatSession,
        instruction: str,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken | None,
    ) -> ChatReply:
        r = self._tasks.run(
            session.project,
            instruction,
            approvals=approvals,
            sink=sink,
            grants=grants,
            cancel=cancel,
        )
        verdict = {True: "passed", False: "failed", None: r.status.value}[r.passed]
        return ChatReply(
            kind="task",
            ran=True,
            task_id=r.task_id,
            report=r.report,
            text=f"{r.task_id} {verdict}: {r.summary}\n{r.findings} finding(s)."
            + (f"\nReport: {r.report}" if r.report else ""),
        )

    def _run_qa(
        self,
        session: ChatSession,
        area: str,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken | None,
    ) -> ChatReply:
        design, run = self._qa.full(
            session.project, area, approvals=approvals, sink=sink, grants=grants, cancel=cancel
        )
        cases = "\n".join(f"  {c.id} [{c.priority.value}] {c.title}" for c in design.cases)
        if run is None:
            return ChatReply(
                kind="qa",
                ran=True,
                task_id=design.task_id,
                text=f"{len(design.cases)} draft case(s):\n{cases}\n"
                "Not run yet. Approve with /approve all, then /qa again or `sentinel qa run`.",
            )
        passed = sum(1 for v in run.runs if v.run.status.value == "passed")
        lines = [
            f"  {v.case.id} {v.run.status.value}"
            + (f" (re-check: {v.run.recheck.value})" if v.run.recheck.value else "")
            for v in run.runs
        ]
        return ChatReply(
            kind="qa",
            ran=True,
            report=run.report,
            text=f"{passed} of {len(run.runs)} passed.\n"
            + "\n".join(lines)
            + (f"\nReport: {run.report}\nExcel: {run.excel}" if run.report else ""),
        )

    def _recheck(
        self,
        session: ChatSession,
        finding: str,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
    ) -> ChatReply:
        rep = self._qa.recheck_finding(
            session.project, finding, approvals=approvals, sink=sink, grants=grants
        )
        return ChatReply(
            kind="recheck",
            ran=True,
            task_id=rep.replay_task,
            text=f"{rep.result.verdict.value}: {rep.result.reason}\n"
            f"{rep.finding.id} is now {rep.finding.status.value}.",
        )

    # -- slash commands --------------------------------------------------------------
    def _command(
        self,
        session: ChatSession,
        text: str,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken | None,
    ) -> ChatReply:
        name, _, arg = text[1:].partition(" ")
        name, arg = name.lower(), arg.strip()
        project = session.project

        def done(body: str) -> ChatReply:
            return ChatReply(kind="command", text=body)

        def need(what: str) -> str:
            if not arg:
                raise NotFoundError(f"Usage: /{name} {what}")
            return arg

        match name:
            case "exit" | "quit" | "q":
                return ChatReply(kind="exit", text="Bye.")
            case "help" | "?":
                return done(HELP)
            case "status":
                return done(self._with(project, _runs) or "No runs yet.")
            case "findings":
                return done(self._with(project, _findings) or "No findings yet.")
            case "cases":
                return done(self._with(project, _cases) or "No test cases yet. Try /qa AREA.")
            case "verify" | "reject":
                status = Verification.VERIFIED if name == "verify" else Verification.REJECTED
                f = self._findings.set_status(
                    project, need("FINDING_ID"), status, "set in chat by a person"
                )
                return done(f"{f.id} is now {f.status.value}: {f.title}")
            case "approve":
                changed = self._qa.set_status(project, need("IDS|all").split(), CaseStatus.APPROVED)
                return done(f"Approved: {', '.join(c.id for c in changed) or 'none'}")
            case "report":
                task = arg or self._latest_task(project)
                return done(f"Report: {self._reports.build(project, task).html}")
            case "summary":
                return done(f"Summary: {self._reports.summary(project).html}")
            case "models":
                routes = self._routes()
                body = "\n".join(f"{r}: {' -> '.join(c) or '(not set)'}" for r, c in routes.items())
                return done(body or "No model routes set.")
            case "run":
                return self._run_task(session, need("INSTRUCTION"), approvals, sink, grants, cancel)
            case "qa":
                return self._run_qa(session, need("AREA"), approvals, sink, grants, cancel)
            case "recheck":
                return self._recheck(session, need("FINDING_ID"), approvals, sink, grants)
            case _:
                return done(f"Unknown command /{name}. Type /help.")

    # -- context from records ----------------------------------------------------------
    def context(self, project_name: str) -> str:
        def build(p: Project) -> str:
            history = HistoryStore(p.db, p.log_dir)
            recent = history.list(1)
            steps = history.steps(recent[0].id)[-15:] if recent else []
            return SYSTEM_PROMPT.format(
                project=p.profile.name,
                targets="\n".join(f"- {t.name}: {t.url} ({t.env.value})" for t in p.profile.targets)
                or "(none)",
                runs=_runs(p) or "(none)",
                findings=_findings(p) or "(none)",
                cases=_cases(p) or "(none)",
                qa=_qa_summary(p) or "(none)",
                steps="\n".join(
                    f"- {s.seq}. {s.tool} {'ok' if s.ok else 'FAILED'}: "
                    f"{s.observation.splitlines()[0][:140] if s.observation else ''}"
                    for s in steps
                )
                or "(none)",
                knowledge=KnowledgeStore(p.db).prompt_context(),
            )

        return self._with(project_name, build)

    def _latest_task(self, project_name: str) -> str:
        def latest(p: Project) -> str:
            tasks = HistoryStore(p.db, p.log_dir).list(1)
            if not tasks:
                raise NotFoundError("No runs yet.")
            return tasks[0].id

        return self._with(project_name, latest)

    def _save(self, session: ChatSession, role: str, text: str) -> None:
        self._with(session.project, lambda p: CaseStore(p.db).add_message(session.id, role, text))

    def _with[T](self, project_name: str, fn: Callable[[Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(project)
        finally:
            project.close()


def parse_intent(raw: str) -> Intent:
    """The model's JSON reply; plain text (or broken JSON) is treated as an answer."""
    match = _JSON.search(raw or "")
    if match:
        try:
            return Intent.model_validate(json.loads(match.group(0)))
        except (ValueError, ValidationError):
            pass
    return Intent(type="answer", text=(raw or "").strip())


def _runs(p: Project, limit: int = 8) -> str:
    return "\n".join(
        f"- {t.id} [{t.status.value}] {t.instruction.splitlines()[0][:80]}"
        + (f" -> {t.summary[:120]}" if t.summary else "")
        for t in HistoryStore(p.db, p.log_dir).list(limit)
    )


def _findings(p: Project, limit: int = 15) -> str:
    return "\n".join(
        f"- {f.id} [{f.severity.value}, {f.status.value}] {f.title} (run {f.task_id})"
        for f in FindingStore(p.db).list()[-limit:]
    )


def _cases(p: Project, limit: int = 20) -> str:
    return "\n".join(
        f"- {c.id} [{c.priority.value}, {c.status.value}] {c.title}"
        for c in CaseStore(p.db).list()[-limit:]
    )


def _qa_summary(p: Project) -> str:
    store = CaseStore(p.db)
    batches = store.batches()
    if not batches:
        return ""
    runs = store.runs(batch=batches[-1])
    counts: dict[str, int] = {}
    for r in runs:
        counts[r.status.value] = counts.get(r.status.value, 0) + 1
    parts = ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
    detail = "\n".join(
        f"- {r.case_id} {r.status.value}"
        + (f" (re-check: {r.recheck.value})" if r.recheck.value else "")
        + (f": {r.actual[:100]}" if r.actual else "")
        for r in runs
    )
    return f"{batches[-1]}: {parts}\n{detail}"
