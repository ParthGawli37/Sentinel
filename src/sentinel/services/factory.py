"""Wires the services for a given home folder and environment."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from sentinel.adapters.android.adb import AdbClient, find_adb
from sentinel.adapters.android.bluestacks import BlueStacks, find_bluestacks
from sentinel.adapters.android.emulator import AndroidEmulator
from sentinel.adapters.api.http import HttpAdapter
from sentinel.adapters.browser.playwright_adapter import BrowserSession, print_pdf
from sentinel.adapters.frameworks.maven_testng import MavenRunner
from sentinel.core.errors import SentinelError
from sentinel.core.paths import sentinel_home
from sentinel.llm.client import LLMClient
from sentinel.ports.contracts import ProgressEvent, ProgressSink
from sentinel.reporting.findings import FindingStore
from sentinel.services.auto import AutoService
from sentinel.services.automation import AutomationService
from sentinel.services.chat import ChatService
from sentinel.services.demo import DemoService
from sentinel.services.devices import DeviceService, connect_bluestacks
from sentinel.services.documents import DocumentService
from sentinel.services.guide import GuideService
from sentinel.services.investigate import InvestigateService
from sentinel.services.knowledge import KnowledgeService
from sentinel.services.logs import LogService
from sentinel.services.projects import ProjectService
from sentinel.services.providers import ProviderService
from sentinel.services.qa import QAService
from sentinel.services.recommend import RecommendService
from sentinel.services.reports import FindingsService, ReportService
from sentinel.services.research import ResearchService
from sentinel.services.resume import ResumeService
from sentinel.services.schedules import ScheduleService
from sentinel.services.settings_mode import SettingsService
from sentinel.services.tasks import TaskService
from sentinel.tools.android import android_tools
from sentinel.tools.browser import browser_tools
from sentinel.tools.builtin import finish_tool, http_get_tool
from sentinel.tools.common import ScreenTracker, common_tools
from sentinel.tools.contract import Toolkit
from sentinel.workspace.keys import KeyringStore, KeyStore, MemoryKeyStore
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.locators import LocatorStore
from sentinel.workspace.logins import LoginStore, SessionCookies
from sentinel.workspace.profiles import Project, ProjectStore
from sentinel.workspace.settings import SettingsStore


@dataclass(frozen=True)
class Services:
    home: Path
    projects: ProjectService
    providers: ProviderService
    tasks: TaskService
    reports: ReportService
    findings: FindingsService
    knowledge: KnowledgeService
    demo: DemoService
    devices: DeviceService
    schedules: ScheduleService
    qa: QAService
    auto: AutoService
    chat: ChatService
    documents: DocumentService
    recommend: RecommendService
    logs: LogService
    resume: ResumeService
    guide: GuideService
    settings: SettingsService
    automation: AutomationService


def build_services(
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    *,
    headless: bool | None = None,
    keys: KeyStore | None = None,
    unattended: bool = False,
) -> Services:
    """``headless`` None follows the saved setting (``/browser show|hide``), read at the
    start of every run so the switch works at once. ``keys`` defaults to the OS keyring
    for a real run (no ``env`` given) and to an empty in-memory store when an ``env`` is
    passed (tests), or SENTINEL_KEYRING=off. ``unattended``: scheduled runs, so the
    phone's window stays hidden."""
    real = env is None
    env = dict(os.environ) if env is None else env
    home = home or sentinel_home(env)
    if keys is None:
        use_keyring = real and env.get("SENTINEL_KEYRING", "").lower() != "off"
        keys = KeyringStore() if use_keyring else MemoryKeyStore()
    providers = ProviderService(home, env, keys)
    logins = LoginStore(keys)
    channel = env.get("SENTINEL_BROWSER") or None

    def routed(role: str, *, lively: bool | None = None) -> Callable[[ProgressSink], LLMClient]:
        def build(sink: ProgressSink) -> LLMClient:
            def on_fallback(src: str, dst: str) -> None:
                sink.publish(
                    ProgressEvent(
                        kind="provider.fallback",
                        message=f"{src} is slow or down; also asking {dst}",
                    )
                )

            def on_backup(primary: str, used: str) -> None:
                sink.publish(
                    ProgressEvent(
                        kind="provider.backup",
                        message=f"{used.split('/')[-1]} (backup while "
                        f"{primary.split('/')[-1]} is slow; it rejoins by itself)",
                    )
                )

            return providers.router(
                role, on_fallback=on_fallback, on_backup=on_backup, lively=lively
            )

        return build

    # Which model does what (ADR-054). Demanding work gets the powerful one, quick work the
    # fast one, and the steps of a run an able one that is quick enough for many steps.
    llm = routed("actor")
    planner = routed("planner")  # plans, reviews, documents, recommendations
    talk = routed("chat")  # replies in the chat
    think = routed("planner", lively=True)  # a hard question in the chat
    quick = routed("chat", lively=False)  # small reading jobs

    # BlueStacks is looked up only for a real run; tests pass an env and get none.
    found_bs = find_bluestacks(env=env) if real else None

    def bluestacks() -> BlueStacks | None:
        return BlueStacks(found_bs) if found_bs else None

    # Sentinel's own Android phone (ADR-048): Windows only for now, like BlueStacks.
    emulator = AndroidEmulator(home / "android") if real and sys.platform == "win32" else None

    def adb_exe() -> str | None:
        if emulator is not None and emulator.installed():
            return emulator.adb  # one ADB for all: two versions stop each other
        return find_adb(env) or (found_bs and str(found_bs.install / "HD-Adb.exe")) or None

    devices = DeviceService(
        AdbClient(adb=adb_exe(), on_empty=connect_bluestacks(bluestacks())),
        bluestacks(),
        emulator=emulator,
        settings=SettingsStore(home),
        unattended=unattended,
    )

    def tools(project: Project) -> Toolkit:
        knowledge = KnowledgeStore(project.db)
        screen = ScreenTracker()
        hosts = [urlsplit(t.url).hostname or "" for t in project.profile.targets]
        cookies = SessionCookies(keys, project.profile.name, hosts, project.role)
        hide = headless if headless is not None else not SettingsStore(home).load().show_browser
        session = BrowserSession(
            channel=channel, headless=hide, cookies=cookies, downloads=project.root / "downloads"
        )
        specs = [
            *browser_tools(
                session,
                knowledge,
                screen,
                project.root / "uploads",
                login=lambda: logins.get(project.profile.name, project.role),
                locators=LocatorStore(project.db),
                paced=project.paced,
            ),
            *common_tools(
                screen,
                knowledge,
                FindingStore(project.db),
                workflows_file=project.root / "reports" / "workflows.md",
                project=project.profile.name,
            ),
            http_get_tool(HttpAdapter()),
            finish_tool(),
        ]
        targets = project.profile.targets
        if any(t.url.startswith("android://") for t in targets):
            apk = next((t.apk for t in targets if t.url.startswith("android://") and t.apk), "")
            adb = AdbClient(
                adb=adb_exe(),
                serial=env.get("ANDROID_SERIAL") or None,
                on_empty=connect_bluestacks(bluestacks()),
                pick=lambda a: devices.pick(a, apk),
            )
            specs[0:0] = android_tools(
                adb,
                targets,
                knowledge,
                screen,
                locators=LocatorStore(project.db),
                refresh=lambda file: devices.refresh_app(adb, file),
            )
        return Toolkit(specs=specs, closers=[session.close], capture=screen.take)

    reports = ReportService(home, pdf=lambda html, pdf: print_pdf(str(html), str(pdf), channel))

    def refresh_summary(project: str) -> None:
        reports.summary(project)

    tasks = TaskService(
        home,
        llm=llm,
        planner=planner,
        tools=tools,
        secrets=providers.secrets(),
        # Asked for each run, so a key added in the chat is hidden too.
        project_secrets=lambda name: [
            *providers.secrets(),
            *logins.passwords(name, _roles(home, name)),
        ],
        reporter=lambda project, task: Path(reports.build(project, task).html),
    )
    findings = FindingsService(home)
    qa = QAService(home, tasks, reviewer=planner, reader=quick)
    schedules = ScheduleService(home, tasks, on_run=refresh_summary)
    demo = DemoService(home)
    auto = AutoService(home, tasks, qa)
    guide = GuideService(home)
    investigate = InvestigateService(
        home,
        tasks,
        qa,
        reporter=lambda project, task: Path(reports.build(project, task).html),
        guide=guide.build,
    )

    def private(name: str) -> list[str]:
        saved = [logins.get(name, role) for role in ["", *_roles(home, name)]]
        return [
            *providers.secrets(),
            *(v for got in saved if got is not None for v in (got.username, got.password)),
        ]

    automation = AutomationService(
        home,
        logins=logins,
        runner=MavenRunner(env),
        secrets=lambda name: [*providers.secrets(), *logins.passwords(name, _roles(home, name))],
    )
    research = ResearchService(home, search=providers.web_search, private=private)
    documents = DocumentService(home, llm=planner, reader=quick, qa=qa, research=research)
    recommend = RecommendService(home, llm=planner, guide=guide, research=research)
    chat = ChatService(
        home,
        documents=documents,
        recommend=recommend,
        research=research,
        llm=talk,
        thinker=think,
        tasks=tasks,
        qa=qa,
        findings=findings,
        reports=reports,
        providers=providers,
        schedules=schedules,
        demo=demo,
        logins=logins,
        auto=auto,
        devices=devices,
        investigate=investigate,
        guide=guide,
        automation=automation,
    )

    def all_secrets() -> list[str]:
        saved = [pw for p in ProjectStore(home).list() for pw in logins.passwords(p.name, p.roles)]
        return [*providers.secrets(), *saved]

    logs = LogService(home, all_secrets)
    return Services(
        home=home,
        projects=ProjectService(home),
        providers=providers,
        tasks=tasks,
        reports=reports,
        findings=findings,
        knowledge=KnowledgeService(home),
        demo=demo,
        devices=devices,
        schedules=schedules,
        qa=qa,
        auto=auto,
        chat=chat,
        recommend=recommend,
        documents=documents,
        logs=logs,
        resume=ResumeService(home),
        guide=guide,
        settings=SettingsService(home, providers, chat, all_secrets, logs),
        automation=automation,
    )


def _roles(home: Path, project: str) -> list[str]:
    try:
        return ProjectStore(home).get(project).roles
    except SentinelError:
        return []
