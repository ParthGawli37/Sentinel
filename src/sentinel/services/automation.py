"""AutomationService: the person's own test framework, run and read from Sentinel (ADR-051).

Repeat runs are plain test code, so they use no model and no tokens. This service finds
out what the framework offers, gives it the saved logins, starts one suite through the
tool pipeline and keeps the results as records.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

from pydantic import BaseModel

from sentinel.adapters.frameworks.maven_testng import (
    Account,
    Framework,
    MavenRun,
    MavenRunner,
    detect,
    own_reports,
)
from sentinel.adapters.frameworks.results import masker, read_testng
from sentinel.core.errors import ConfigError
from sentinel.core.ids import new_id
from sentinel.core.redact import Redactor
from sentinel.evidence.store import EvidenceStore
from sentinel.history.automation import AutomationRun, AutomationStore, TestStatus
from sentinel.history.store import HistoryStore, StepRecord, TaskStatus
from sentinel.policy.audit import AuditLog
from sentinel.policy.engine import Decision, EnvClass, Permission, PolicyEngine
from sentinel.ports.contracts import ApprovalPort, ProgressEvent, ProgressSink
from sentinel.reporting.html import render_automation
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.tasks import classifier
from sentinel.tools.contract import ToolContext
from sentinel.tools.framework import framework_tool
from sentinel.tools.pipeline import ToolPipeline
from sentinel.tools.registry import ToolRegistry
from sentinel.workspace.logins import LoginStore, SiteLogin
from sentinel.workspace.profiles import ProjectStore

# Keys a framework could use to ask an AI model by itself (a self-healing locator): left
# out of its environment, so a repeat run really costs no tokens.
AI_KEYS = (
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "NVIDIA_API_KEY", "NIM_API_KEY", "GROQ_API_KEY",
    "OPENROUTER_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
)  # fmt: skip
_STRICT = [EnvClass.PRODUCTION, EnvClass.UNCLASSIFIED, EnvClass.STAGING, EnvClass.LOCAL]


class AutomationResult(BaseModel):
    run: AutomationRun
    report: str

    @property
    def line(self) -> str:
        return outcome_line(self.run)


class LoginPlan(BaseModel):
    """Which saved login goes to which account of the framework."""

    env: dict[str, str] = {}
    roles: list[str] = []
    missing: list[str] = []
    drop: list[str] = []


def _no_secrets(_project: str) -> list[str]:
    return []


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def match_account(account: Account, roles: list[str]) -> str:
    """The saved role that is this account: the same name, or the only one whose name
    has the account's word in it. "" when none is, or when it is not clear which."""
    names = {"".join(_words(account.title)), "".join(_words(account.prefix))}
    for role in roles:
        if "".join(_words(role)) in names:
            return role
    near = [r for r in roles if set(_words(account.prefix)) <= set(_words(r))]
    return near[0] if len(near) == 1 else ""


class AutomationService:
    def __init__(
        self,
        home: Path,
        *,
        logins: LoginStore,
        runner: MavenRunner | None = None,
        secrets: Callable[[str], list[str]] | None = None,
    ) -> None:
        """``secrets``: every value to hide for a project (keys and saved passwords)."""
        self._projects = ProjectStore(home)
        self._logins = logins
        self._runner = runner or MavenRunner()
        self._names: dict[str, list[str]] = {}
        self._secrets = secrets or _no_secrets

    def connect(self, project_name: str, folder: str) -> Framework:
        """Remember the framework's folder. Only reads it."""
        framework = detect(folder)
        profile = self._projects.get(project_name)
        profile.framework = framework.root
        self._projects.update(profile)
        self._names.pop(framework.root, None)
        return framework

    def connected(self, project_name: str) -> str:
        return self._projects.get(project_name).framework

    def framework(self, project_name: str) -> Framework:
        """Read again each time, so new suites show up at once."""
        folder = self.connected(project_name)
        if not folder:
            raise ConfigError(
                "No automation framework is connected to this project yet. Say "
                '"connect my framework at C:\\path\\to\\framework".'
            )
        return detect(folder)

    def suite_names(self, project_name: str) -> list[str]:
        """The web suites, for type-ahead; [] when the folder is missing or not connected.
        Read once per start: this is asked for on every line typed."""
        folder = self.connected(project_name)
        if not folder:
            return []
        if folder not in self._names:
            try:
                self._names[folder] = [s.name for s in detect(folder).suites if not s.mobile]
            except ConfigError:
                return []
        return self._names[folder]

    def latest(self, project_name: str, suite: str = "") -> AutomationResult:
        project = self._projects.open(project_name)
        try:
            run = AutomationStore(project.db).latest(suite)
            return AutomationResult(run=run, report=str(_report(project.root, run, project_name)))
        finally:
            project.close()

    def logins(self, project_name: str, framework: Framework, role: str = "") -> LoginPlan:
        """The environment variables to set. With a ``role`` only that login is given, and
        any other one set on this PC is taken away for the run."""
        roles = self._projects.get(project_name).roles
        plan = LoginPlan()
        matched = {a.prefix: match_account(a, roles) for a in framework.accounts}
        if role:
            chosen = [a for a in framework.accounts if matched[a.prefix].lower() == role.lower()]
            if not chosen:
                known = ", ".join(a.title for a in framework.accounts) or "none"
                raise ConfigError(
                    f"The framework has no account I can match to {role}. Its accounts: {known}."
                )
            for a in framework.accounts:
                if a not in chosen:
                    plan.drop += [a.user_var, a.password_var]
        else:
            chosen = framework.accounts
        for a in chosen:
            login = self._logins.get(project_name, matched[a.prefix]) if matched[a.prefix] else None
            if login is None and len(framework.accounts) == 1:
                login = self._logins.get(project_name)  # one account, one login
            if login is None:
                plan.missing.append(a.title)
                continue
            self._give(plan, a, login)
        if role and not plan.roles:
            raise ConfigError(f'No login is saved for {role}. Say "save a login for {role}".')
        return plan

    @staticmethod
    def _give(plan: LoginPlan, account: Account, login: SiteLogin) -> None:
        plan.env[account.user_var] = login.username
        plan.env[account.password_var] = login.password
        plan.roles.append(login.role or account.title)

    def run(
        self,
        project_name: str,
        suite: str,
        *,
        role: str = "",
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
    ) -> AutomationResult:
        """Run one suite as the framework itself would. Asks once, for the whole run."""
        fw = self.framework(project_name)
        chosen = fw.suite(suite)
        if chosen.mobile:
            raise ConfigError(
                f"{chosen.name} tests the Android app. I run the web suites for now; "
                "Android is the last step of the automation plan."
            )
        environment = fw.environment_for(chosen.name)
        sites = fw.sites.get(environment, {})
        plan = self.logins(project_name, fw, role) if sites else LoginPlan()
        hidden = [*self._secrets(project_name), *(plan.env[k] for k in plan.env)]
        passwords = [plan.env[a.password_var] for a in fw.accounts if a.password_var in plan.env]
        redact = Redactor([*self._secrets(project_name), *passwords])
        project = self._projects.open(project_name)
        try:
            classify = classifier(project)
            target = _target(sites, classify)
            if classify(target) is EnvClass.UNCLASSIFIED:
                raise ConfigError(
                    f"The framework is set up for {target}, which is not the site of this "
                    "project. Open the project of that site, or change the framework's settings."
                )
            policy = PolicyEngine(grants)
            if policy.decide(Permission.EXECUTE, classify(target)) is Decision.DENY:
                raise ConfigError(
                    f"The framework is set up for {target}, a live site. I only look there, so "
                    "I do not run test suites on it."
                )
            history = HistoryStore(project.db, project.log_dir, redact)
            task_id = new_id("task")
            who = f" as {role}" if role else ""
            history.create_task(task_id, f"Run the automation suite {chosen.name}{who}")
            history.update(task_id, status=TaskStatus.EXECUTING)
            run = AutomationRun(
                task_id=task_id, suite=chosen.name, environment=environment,
                site=target if sites else "", roles=plan.roles,
                no_login=plan.missing, created_at=datetime.now(UTC).isoformat(),
            )  # fmt: skip
            started = time.time()

            def go(name: str, token: CancellationToken) -> MavenRun:
                return self._runner.run(
                    fw, name, environment, extra_env=plan.env, drop=[*AI_KEYS, *plan.drop],
                    cancel=token,
                    progress=lambda m: sink.publish(
                        ProgressEvent(kind="automation.step", message=m)
                    ),
                )  # fmt: skip

            mask = masker(hidden, redact)

            def read(got: MavenRun) -> str:
                run.command = redact(" ".join(["mvn", *got.command[1:]]))
                run.exit_code, run.stopped, run.seconds = got.exit_code, got.stopped, got.seconds
                if got.results_xml and not got.stopped:
                    try:
                        run.results = read_testng(got.results_xml, fw.case_ids)
                    except ElementTree.ParseError as exc:
                        raise ConfigError(f"I cannot read the framework's results: {exc}") from exc
                for r in run.results:
                    r.name, r.title, r.reason = mask(r.name), mask(r.title), mask(r.reason)
                return outcome_line(run) if run.results else why_nothing_ran(got)

            tool = framework_tool(
                target=target, sites=list(sites.values()), run=go, mask=mask, done=read
            )
            pipeline = ToolPipeline(
                registry=ToolRegistry([tool]),
                policy=policy,
                approvals=approvals,
                evidence=EvidenceStore(project.evidence_dir, project.db),
                audit=AuditLog(project.db),
                classify=classify,
                redact=redact,
            )
            obs = pipeline.invoke(
                "framework_run", {"suite": chosen.name},
                ToolContext(task_id=task_id, cancel=cancel or CancellationToken()),
            )  # fmt: skip
            history.add_step(
                StepRecord(
                    task_id=task_id, seq=1, tool="framework_run",
                    arguments=f'{{"suite": "{chosen.name}"}}', decision=obs.decision.value,
                    ok=obs.ok, observation=obs.text, evidence_ids=obs.evidence_ids,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )  # fmt: skip
            said = obs.text.split("\nEvidence: ")[0]
            status = TaskStatus.DONE if run.results else TaskStatus.FAILED
            if run.stopped or obs.decision is Decision.DENY:
                status = TaskStatus.CANCELLED
            history.update(task_id, status=status, summary=said)
            if obs.decision is Decision.DENY:
                raise ConfigError("OK, not running it.")
            if not run.results:
                raise ConfigError(said)
            run.evidence_ids = obs.evidence_ids
            run.own_reports = own_reports(fw.root, started)
            store = AutomationStore(project.db)
            if before := store.runs(chosen.name):
                run.compare(before[-1])
            store.save(run)
            return AutomationResult(run=run, report=str(_report(project.root, run, project_name)))
        finally:
            project.close()


def _target(sites: dict[str, str], classify: Callable[[str], EnvClass]) -> str:
    """The address the permission is asked for: a live one if there is any among them.
    An address that belongs to no project counts only when none of them does."""
    if not sites:
        return "sentinel:framework"  # the framework's own local pages
    ranked = sorted(sites.values(), key=lambda u: _STRICT.index(classify(u)))
    known = [u for u in ranked if classify(u) is not EnvClass.UNCLASSIFIED]
    return known[0] if known else ranked[0]


def outcome_line(run: AutomationRun) -> str:
    s = TestStatus
    parts = [f"{run.count(s.PASSED, s.FLAKY)} passed"]
    if n := run.count(s.FAILED):
        parts.append(f"{n} failed a check")
    if n := run.count(s.BROKEN):
        parts.append(f"{n} could not finish")
    if n := run.count(s.SKIPPED):
        parts.append(f"{n} skipped")
    return f"{run.suite}: {len(run.results)} tests, {', '.join(parts)}"


def why_nothing_ran(got: MavenRun) -> str:
    """One plain line for a run without results, from the runner's own output."""
    if got.stopped:
        return f"Stopped before the end ({got.stopped}). No results were kept."
    errors = [
        ln.split("]", 1)[1].strip() for ln in got.log.splitlines() if ln.startswith("[ERROR]")
    ]
    first = next((e for e in errors if e), "") or (got.log.splitlines() or ["no output"])[-1]
    if "COMPILATION ERROR" in got.log:
        detail = next((e for e in errors if ".java" in e), first)
        return f"The framework does not compile, so no test ran: {detail[:300]}"
    if "JAVA_HOME" in got.log:
        return "Maven did not find Java. Install a JDK and set JAVA_HOME, then try again."
    return f"No test ran. Maven said: {first[:300]}"


def _report(root: Path, run: AutomationRun, project: str) -> Path:
    return render_automation(run, project, outcome_line(run), root / "reports" / run.task_id)
