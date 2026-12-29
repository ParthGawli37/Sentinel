"""InvestigateService: Sentinel checks on its own whether an app works (ADR-032).

Given a site or an app, without waiting for orders: open it, map it, walk every page or
screen, look for defects in the code (script errors, failed calls, crashes), the UI and
the mechanism (controls that do nothing), re-check what it found, then give a verdict.
The verdict comes from the stored records (rule 6), never from the model's wording.

It is look-only: it may open pages, follow links and use controls that change no data
(tabs, sort, filters, paging, opening and cancelling dialogs). It never types, saves,
sends, deletes or pays, so it needs no question before it starts.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel

from sentinel.analysis.recheck import signals
from sentinel.history.store import HistoryStore, StepRecord, TaskStatus
from sentinel.ports.contracts import (
    ApprovalDecision,
    ApprovalRequest,
    ProgressEvent,
    ProgressSink,
)
from sentinel.reporting.findings import Finding, FindingStore, Severity, Verification
from sentinel.reporting.guide import AccessRow, PageSeen
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.qa import QAService
from sentinel.services.tasks import TaskService
from sentinel.tools.android import UNNAMED_TAP
from sentinel.workspace.profiles import Project, ProjectStore

MAX_PAGES = 40
MAX_MINUTES = 20
MAX_RECHECKS = 5

INVESTIGATE_MARK = "Investigate whether this site works"
WEB_PROMPT = """Investigate whether this site works: {url}
You are checking it on your own, look-only. Nobody gave you a test; find out.
1. Open {url}. Does it open? Note the load, the HTTP status, console errors and failed
   requests.
2. Read the main navigation (top bar, sidebar, menus) in the app's order.
3. Visit every page of the navigation once, up to {pages} pages. On each page look for:
   - code defects: console errors, failed or 5xx calls, error JSON, error pages;
   - UI defects: broken images, cut-off or overlapping text, blank areas, things off
     the screen, error text shown to the user;
   - mechanism defects: links that lead nowhere or to the wrong page, tabs, sort,
     filters, paging and dialogs that do nothing or throw an error. Try them: clicking
     them changes no data. Open a dialog, then close it with Cancel or Close.
   Click by name only, for one of these checks, and say in `why` what should happen.
   Never click something without a name, or just to see what it does.
4. If a login form appears and `browser_login` is offered, log in and check the pages
   behind it too. If it is not offered, stop at the login page and say so.{role}
5. Learn the site as you go, to guide people later: on each module's main page call
   `save_workflow` with what it is (module), why it is there (purpose: what users do
   there), how it is used (steps, fields, buttons), whom it is for (roles: {whom}) and
   the rules you saw (required fields, limits, messages). In `usage` write one line per
   role: when they come here, what for, and how.
6. Record every defect you saw with `record_finding` (steps, expected, actual, the
   evidence of the step that showed it). Only what you saw, never a guess.
Never type into forms, submit, save, send, delete, pay or log out: those are refused.
Then call `finish`: how many pages you checked and what is wrong (passed = true when
nothing is wrong)."""

APP_PROMPT = """Investigate whether the Android app {app} works. It is installed and open.
You are checking it on your own, look-only. Nobody gave you a test; find out.
1. Read the screen with `android_screen`. Did the app start? Did it crash or freeze?
2. Visit every tab, menu item and main screen once, up to {pages} screens: tap it by
   its name, read it, press back. Tap only what opens a screen or shows more; never tap
   something just to see what happens. On each screen look for crashes and logcat errors,
   error text, blank or broken screens, cut-off text, and buttons, tabs or menus that do nothing.
3. If a login screen appears, stop there and say so (no typing).
4. Record every defect you saw with `record_finding` (steps, expected, actual, the
   evidence of the step that showed it). Only what you saw, never a guess.
Never type, save, send, delete or pay: those are refused.
Then call `finish`: how many screens you checked and what is wrong (passed = true when
nothing is wrong)."""

ROLE_LINE = """
   You are checking it as the role "{role}": `browser_login` uses that role's saved
   login (if the form has a role list, give its ID as role_element). If this role can
   open a page it should not reach (for example admin pages for a non-admin role),
   record it as a finding. If you see a roles and permissions page, pick each
   role in its list in turn (this changes nothing until Save, which you never press), write
   what each may do in `usage`, then compare it with what this role can see and record
   every difference."""

# Actions that only move around or show something; typing, uploads and dragging are
# never safe here. Clicks are checked once more on the element's words below.
_SAFE_ACTIONS = {
    "browser_click", "browser_hover", "browser_press", "browser_select", "browser_windows",
    "browser_dialogs", "browser_login", "browser_scroll", "android_tap", "android_key",
    "android_swipe", "android_launch",
}  # fmt: skip
# Words on a button or link that would save, send or change something.
_CHANGES = re.compile(
    r"\b(save|submit|create|confirm|ok|yes|apply|send|post|publish|register|sign ?up|"
    r"book|reserve|approve|reject|assign|upload|import|reset|clear|log ?out|sign ?out|"
    r"delete|remove|pay|buy|checkout|order|update|add to)\b",
    re.IGNORECASE,
)
_SAFE_KEYS = re.compile(
    r"^Press (Escape|Tab|ArrowUp|ArrowDown|ArrowLeft|ArrowRight|PageUp|PageDown|Home|End)$"
)


class LookOnlyApprovals:
    """Answers for the investigation: yes only to looking and to controls that change
    no data; no to everything else. Production sites never ask (policy denies first)."""

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        if request.permission != "execute" or request.action not in _SAFE_ACTIONS:
            return ApprovalDecision.DENY
        if request.action == "browser_press" and not _SAFE_KEYS.match(request.plain):
            return ApprovalDecision.DENY
        if request.action == "browser_login":
            return ApprovalDecision.ALLOW
        if request.plain == UNNAMED_TAP or re.fullmatch(
            r"Tap a\d+|Click an element|Click (\w+ )*\"e\d+\"", request.plain
        ):
            return ApprovalDecision.DENY  # nobody can tell what it would do
        label = request.plain.partition(" ")[2]  # 'Click button "Save"' -> button "Save"
        return ApprovalDecision.DENY if _CHANGES.search(label) else ApprovalDecision.ALLOW


class Verdict(StrEnum):
    WORKS = "works"
    PROBLEMS = "works with problems"
    BROKEN = "broken"
    NOT_CHECKED = "could not check"


class RoleRun(BaseModel):
    """One pass of the investigation, as one role ("" = the site's one login)."""

    role: str
    task_id: str
    verdict: Verdict
    reason: str
    pages: list[PageSeen]


class Investigation(BaseModel):
    project: str
    task_id: str
    verdict: Verdict
    reason: str
    pages: int
    findings: list[Finding]
    confirmed: int  # findings a re-check reproduced
    login_wall: bool
    limit: str  # "" or why it stopped early
    app: bool = False
    roles: list[RoleRun] = []
    access: list[AccessRow] = []  # who can open what (ADR-033), from the records
    report: str | None = None
    guide: str | None = None  # the site guide written from what it learned


class _Deadline(CancellationToken):
    """Stops at the person's Esc or when the time limit is reached."""

    def __init__(self, parent: CancellationToken | None, minutes: float) -> None:
        super().__init__()
        self._parent = parent
        self._end = time.monotonic() + minutes * 60

    @property
    def cancelled(self) -> bool:
        if self._parent is not None and self._parent.cancelled:
            self.reason = self._parent.reason
            return True
        if time.monotonic() >= self._end:
            self.reason = self.reason or "time limit"
            return True
        return super().cancelled

    @property
    def timed_out(self) -> bool:
        return self.reason == "time limit"


_PAGE = re.compile(r"Now on page: .* at (\S+)")
_TITLED = re.compile(r"Now on page: '(.*)' at (\S+)")
_OPEN_TOOLS = ("browser_open", "http_get", "android_launch", "android_screen")
_LOGIN_WALL = re.compile(r"\b(log ?in|sign ?in|password)\b", re.IGNORECASE)


def judge(
    steps: list[StepRecord], findings: list[Finding], *, app: bool
) -> tuple[Verdict, str, int]:
    """The verdict from the stored records only: verdict, one-line reason, pages."""
    findings = [f for f in findings if f.status is not Verification.REJECTED]
    pages = _pages(steps, app=app)
    first = next((s for s in steps if s.tool in _OPEN_TOOLS and s.decision == "allow"), None)
    if first is None:
        return Verdict.NOT_CHECKED, "it never got to open the app", 0
    if any("APP CRASHED" in s.observation for s in steps):
        return Verdict.BROKEN, "the app crashed", pages
    if not any(_opened(s) for s in steps if s.tool in _OPEN_TOOLS):
        return Verdict.BROKEN, "it does not open", pages
    critical = [f for f in findings if f.severity is Severity.CRITICAL]
    if critical:
        return Verdict.BROKEN, f"critical problem: {critical[0].title}", pages
    if findings:
        n = len(findings)
        return Verdict.PROBLEMS, f"{n} problem{'s' if n != 1 else ''} found", pages
    errors = signals(steps)
    if errors:
        n = len(errors)
        return Verdict.PROBLEMS, f"the pages showed {n} error{'s' if n != 1 else ''}", pages
    return Verdict.WORKS, "every page checked opened cleanly", pages


_SERVER_ERROR = re.compile(r"HTTP status: 5\d\d")


def _opened(step: StepRecord) -> bool:
    """The page or screen came up (it may still show errors: those are problems)."""
    if step.tool == "browser_open":
        return "Now on page" in step.observation and not _SERVER_ERROR.search(step.observation)
    return step.ok


def _pages(steps: list[StepRecord], *, app: bool) -> int:
    if app:
        return sum(1 for s in steps if s.ok and s.tool.startswith("android_"))
    seen: set[str] = set()
    for s in steps:
        if s.tool == "http_get" and s.decision == "allow":
            seen.add(s.arguments)
        for url in _PAGE.findall(s.observation):
            seen.add(url.strip("'\""))
    return len(seen)


def pages_seen(steps: list[StepRecord]) -> list[PageSeen]:
    """Pages a run reached, in order, by path; a page that ever failed is not ok."""
    seen: dict[str, PageSeen] = {}
    for s in steps:
        for m in _TITLED.finditer(s.observation):
            title, url = m.group(1), m.group(2)
            path = urlsplit(url.strip("'\"")).path or "/"
            ok = s.ok or (path in seen and seen[path].ok)
            seen[path] = PageSeen(path=path, title=title or path, ok=ok and _opened_ok(s))
    return list(seen.values())


def _opened_ok(step: StepRecord) -> bool:
    return not _SERVER_ERROR.search(step.observation)


def access_table(runs: list[RoleRun]) -> list[AccessRow]:
    """Page by role: "opens", "error" or "not seen", in the order pages were first seen."""
    rows: dict[str, AccessRow] = {}
    for run in runs:
        for page in run.pages:
            row = rows.setdefault(page.path, AccessRow(path=page.path, title=page.title, cells={}))
            row.cells[run.role] = "opens" if page.ok else "error"
    for row in rows.values():
        for run in runs:
            row.cells.setdefault(run.role, "not seen")
    return list(rows.values())


_RANK = {Verdict.BROKEN: 3, Verdict.PROBLEMS: 2, Verdict.WORKS: 1, Verdict.NOT_CHECKED: 0}


class InvestigateService:
    def __init__(
        self,
        home: Path,
        tasks: TaskService,
        qa: QAService,
        *,
        reporter: Callable[[str, str], Path | None] | None = None,
        guide: Callable[[str], Path] | None = None,
    ) -> None:
        self._projects = ProjectStore(home)
        self._guide = guide
        self._tasks = tasks
        self._qa = qa
        self._reporter = reporter

    def run(
        self,
        project_name: str,
        *,
        sink: ProgressSink,
        cancel: CancellationToken | None = None,
        app: str = "",
        max_pages: int = MAX_PAGES,
        minutes: float = MAX_MINUTES,
        as_role: str = "",
    ) -> Investigation:
        """Investigate the project's site (or its Android app when ``app`` names it).
        With several role logins saved, the site is checked once as each role, each in
        its own browser session, and the access table says who can open what."""
        profile = self._projects.get(project_name)
        web = [t for t in profile.targets if t.url.startswith(("http://", "https://"))]
        if not app and not web:
            app = profile.name
        url = web[0].url if web else ""
        roles = [] if app else list(profile.roles)
        if as_role in roles:  # "check it as Tenant": that role only
            roles = [as_role]
        passes = roles or [""]
        share = len(passes)
        pages_each = max_pages if share == 1 else max(10, max_pages // share)
        minutes_each = minutes if share == 1 else max(5.0, minutes / share)
        sink.publish(ProgressEvent(kind="investigate.step", message="Checking if it works"))
        look = LookOnlyApprovals()
        runs: list[RoleRun] = []
        all_steps: list[StepRecord] = []
        found: list[Finding] = []
        confirmed, wall, limit = 0, False, ""
        for role in passes:
            if runs and cancel is not None and cancel.cancelled:
                break
            if role:
                sink.publish(
                    ProgressEvent(kind="investigate.step", message=f"Checking it as {role}")
                )
            if app:
                prompt = APP_PROMPT.format(app=app, pages=pages_each)
            else:
                prompt = WEB_PROMPT.format(
                    url=url,
                    pages=pages_each,
                    role=ROLE_LINE.format(role=role) if role else "",
                    whom=f'"{role}"' if role else "the roles the page names, if any",
                )
            deadline = _Deadline(cancel, minutes_each)
            result = self._tasks.run(
                project_name,
                prompt,
                approvals=look,
                sink=sink,
                cancel=deadline,
                max_steps=pages_each * 3,
                report=False,
                role=role,
            )
            task_id = result.task_id
            first = self._records(project_name, task_id)[1]
            for f in first[:MAX_RECHECKS]:
                if deadline.cancelled:
                    break
                sink.publish(
                    ProgressEvent(kind="investigate.step", message=f"Re-checking: {f.title}")
                )
                rep = self._qa.recheck_finding(project_name, f.id, approvals=look, sink=sink)
                confirmed += rep.finding.status is Verification.VERIFIED
            steps, mine = self._records(project_name, task_id)
            verdict, reason, _n = judge(steps, mine, app=bool(app))
            runs.append(
                RoleRun(
                    role=role,
                    task_id=task_id,
                    verdict=verdict,
                    reason=reason,
                    pages=pages_seen(steps),
                )
            )
            all_steps += steps
            found += mine
            if deadline.timed_out:
                limit = limit or f"stopped at the {minutes_each:g}-minute limit"
            elif cancel is not None and cancel.cancelled:
                limit = "stopped by you"
            elif result.status is TaskStatus.FAILED and result.summary.startswith("Stopped after"):
                limit = limit or f"stopped at the {pages_each}-page limit"
            last = next((s for s in reversed(steps) if s.tool in _OPEN_TOOLS), None)
            wall = wall or bool(
                not app
                and last is not None
                and _LOGIN_WALL.search(last.observation)
                and not any(s.tool == "browser_login" and s.ok for s in steps)
            )
        verdict, reason, pages = judge(all_steps, found, app=bool(app))
        if len(runs) > 1:
            worst = max(runs, key=lambda r: _RANK[r.verdict])
            if _RANK[worst.verdict] > _RANK[verdict]:
                verdict, reason = worst.verdict, f"as {worst.role}: {worst.reason}"
        task_id = runs[0].task_id
        report = self._reporter(project_name, task_id) if self._reporter else None
        guide = self._guide(project_name) if self._guide and not app else None
        return Investigation(
            guide=str(guide) if guide else None,
            project=project_name,
            task_id=task_id,
            verdict=verdict,
            reason=reason,
            pages=pages,
            findings=found,
            confirmed=confirmed,
            login_wall=wall,
            limit=limit,
            app=bool(app),
            roles=runs if roles else [],
            access=access_table(runs) if roles else [],
            report=str(report) if report else None,
        )

    def _records(self, project_name: str, task_id: str) -> tuple[list[StepRecord], list[Finding]]:
        def read(p: Project) -> tuple[list[StepRecord], list[Finding]]:
            steps = HistoryStore(p.db, p.log_dir).steps(task_id)
            return steps, FindingStore(p.db).list(task_id)

        return self._with(project_name, read)

    def _with[T](self, project_name: str, fn: Callable[[Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(project)
        finally:
            project.close()


def describe(inv: Investigation) -> str:
    """The result in plain words, built from the records."""
    what = ("screen" if inv.app else "page") + ("" if inv.pages == 1 else "s")
    head = {
        Verdict.WORKS: "It works.",
        Verdict.PROBLEMS: "It works, with problems.",
        Verdict.BROKEN: "It is broken.",
        Verdict.NOT_CHECKED: "I could not check it.",
    }[inv.verdict]
    lines = [f"{head} I checked {inv.pages} {what}: {inv.reason}."]
    for f in inv.findings[:8]:
        mark = "confirmed by a re-check" if f.status is Verification.VERIFIED else "seen once"
        lines.append(f"- {f.title} ({f.severity.value}, {mark})")
    if len(inv.findings) > 8:
        lines.append(f"- and {len(inv.findings) - 8} more")
    if inv.access:
        roles = [r.role for r in inv.roles]
        lines.append("Who can open what (" + ", ".join(roles) + "):")
        for row in inv.access[:12]:
            cells = ", ".join(f"{r} {row.cells.get(r, 'not seen')}" for r in roles)
            lines.append(f"- {row.title}: {cells}")
        if len(inv.access) > 12:
            lines.append(f"- and {len(inv.access) - 12} more pages (in the site guide)")
    if inv.login_wall:
        lines.append("It stopped at the login page. Save a test login and I'll check inside.")
    if inv.limit:
        lines.append(f"I {inv.limit}; I can carry on from here.")
    if inv.report:
        lines.append(f"Report: {inv.report}")
    if inv.guide:
        lines.append(f"Site guide (what, why, how, whom): {inv.guide}")
    return "\n".join(lines)
