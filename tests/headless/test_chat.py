"""Headless counterpart of `sentinel chat` (ADR-012)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest

from sentinel.adapters.api.http import HttpAdapter
from sentinel.core.errors import ConfigError, ProviderError
from sentinel.history.cases import CaseStore
from sentinel.llm import FakeLLM, LLMClient, Message, ToolCall, ToolSchema
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import (
    ApprovalDecision,
    ApprovalRequest,
    HeadlessApprovalPort,
    ProgressSink,
    RecordingProgressSink,
)
from sentinel.services import (
    ChatService,
    FindingsService,
    ProjectService,
    QAService,
    ReportService,
    TaskService,
)
from sentinel.services.auto import AutoService
from sentinel.services.chat import ChatReply, parse_intent
from sentinel.services.typed_login import HIDDEN
from sentinel.tools import ScreenTracker, Toolkit, common_tools, finish_tool, http_get_tool
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project, ProjectStore

SITE = "https://shop.test"


class _Yes:
    def __init__(self) -> None:
        self.asked: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request)
        return ApprovalDecision.ALLOW


class _No(_Yes):
    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request)
        return ApprovalDecision.DENY


def _handler(request: httpx2.Request) -> httpx2.Response:
    if request.url.path == "/cart":
        return httpx2.Response(500, text="Internal error: cart service down")
    return httpx2.Response(200, html="<h1>Shop</h1>")


def _chat(home: Path, llm: LLMClient) -> ChatService:
    http = HttpAdapter(httpx2.Client(transport=httpx2.MockTransport(_handler)))

    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    def tools(p: Project) -> Toolkit:
        from sentinel.reporting.findings import FindingStore

        return Toolkit(
            [
                *common_tools(
                    ScreenTracker(),
                    KnowledgeStore(p.db),
                    FindingStore(p.db),
                    workflows_file=p.root / "reports" / "workflows.md",
                    project=p.profile.name,
                ),
                http_get_tool(http),
                finish_tool(),
            ]
        )

    reports = ReportService(home)
    tasks = TaskService(
        home,
        llm=factory,
        tools=tools,
        reporter=lambda project, task: Path(reports.build(project, task).html),
    )
    qa = QAService(home, tasks)
    return ChatService(
        home,
        llm=factory,
        tasks=tasks,
        qa=qa,
        auto=AutoService(home, tasks, qa, wait_seconds=0, minute=0),
        findings=FindingsService(home),
        reports=reports,
        routes=lambda: {"planner": [], "actor": ["nim:m"]},
    )


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("shop", url=SITE)
    return tmp_path


def _j(**obj: object) -> str:
    return json.dumps(obj)


def test_chat_answers_from_records_then_runs_a_confirmed_task(shop: Path) -> None:
    llm = FakeLLM(
        [
            _j(type="answer", text="No runs yet. Want me to check the cart?"),
            "Sure: " + _j(type="task", instruction=f"Open {SITE}/cart", why="you asked"),
            "plan",
            call("http_get", url=SITE + "/cart"),
            call(
                "record_finding",
                title="Cart is broken",
                severity="high",
                description="500",
                expected="200",
                actual="Internal error: cart service down",
                evidence_ids=[],
            ),
            call("finish", summary="Cart returns 500.", passed=False),
            _j(
                type="answer",
                text="The cart is down, so check checkout next.",
                options=[
                    {"label": "Test checkout", "command": "/qa checkout"},
                    {"label": "Re-check the cart", "command": "/runcases", "recommended": True},
                ],
            ),
            _j(type="answer", text="The cart failed with HTTP 500."),
            _j(type="recheck", finding="", why="x"),
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")
    sink = RecordingProgressSink()
    yes = _Yes()

    first = chat.turn(session, "what failed?", approvals=yes, sink=sink)
    assert first.kind == "answer" and "No runs yet" in first.text
    assert "Recent runs (newest first):\n(none)" in llm.requests[0][0].content

    second = chat.turn(session, "check the cart", approvals=yes, sink=sink)
    assert second.kind == "task" and second.ran and "failed" in second.text
    assert second.report and Path(second.report).exists()
    assert yes.asked[0].target == f"Open {SITE}/cart"
    # The next options come from the model's look at the result, not a fixed list.
    assert "Next: The cart is down" in second.text
    assert [o.command for o in second.options] == ["/runcases", "/qa checkout"]
    assert "Cart returns 500." in (llm.requests[-1][-1].content or "")

    third = chat.turn(session, "and now?", approvals=yes, sink=sink)
    assert third.text == "The cart failed with HTTP 500."
    context = llm.requests[-1][0].content
    assert "Cart is broken" in context and "http_get FAILED" in context
    # The conversation so far is sent back to the model.
    assert [m.role for m in llm.requests[-1][1:]] == ["user", "assistant"] * 2 + ["user"]

    empty = chat.turn(session, "recheck it", approvals=yes, sink=sink)
    assert "could not tell" in empty.text

    resumed = chat.start("shop", resume=True)
    assert resumed.id == session.id and len(resumed.history) == 8
    assert chat.start("shop").id != session.id


def test_declined_and_unreachable_model(shop: Path) -> None:
    llm = FakeLLM([_j(type="qa", area="login", why="QA pass")])
    chat = _chat(shop, llm)
    session = chat.start("shop")
    no = chat.turn(
        session, "test login", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert no.kind == "qa" and not no.ran and "not running" in no.text

    class _Down:
        def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
            raise ProviderError("no key")

    down = _chat(shop, _Down())  # type: ignore[arg-type]
    reply = down.turn(session, "hi", approvals=_Yes(), sink=RecordingProgressSink())
    assert reply.kind == "error" and "not reachable" in reply.text
    blank = down.turn(session, "  ", approvals=_Yes(), sink=RecordingProgressSink())
    assert "what can you do" in blank.text


def test_slash_commands(shop: Path) -> None:
    llm = FakeLLM(
        [
            "plan",
            call("http_get", url=SITE + "/cart"),
            call(
                "record_finding",
                title="Cart is broken",
                severity="high",
                description="500",
                expected="200",
                actual="Internal error: cart service down",
                evidence_ids=[],
            ),
            call("finish", summary="Cart returns 500.", passed=False),
            "no ideas",  # next options after /run: none, so the fixed ones stay
            "no ideas",  # next options after /recheck
            # /qa: design one case; HeadlessApprovalPort then declines running it.
            "plan",
            call(
                "save_test_case",
                title="Cart opens",
                priority="high",
                steps=[f"Open {SITE}/cart"],
                expected="Cart page",
            ),
            call("finish", summary="1 case", passed=True),
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")

    def say(text: str) -> str:
        return chat.turn(
            session, text, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
        ).text

    assert "/recheck ID" in say("/help all")  # the hidden shortcuts too
    assert "/login [ROLE]" in say("/help commands") and "/recheck" not in say("/help commands")
    assert "/" not in say("/help").split("For example:")[0] and "save a login" in say("help")
    assert say("/status") == "No runs yet."
    assert say("/findings") == "No findings yet."
    assert "No test cases" in say("/cases")
    assert "No runs yet" in say("/report")
    assert "Usage: /run" in say("/run")
    ran = chat.turn(
        session,
        f"/run Open {SITE}/cart",
        approvals=HeadlessApprovalPort(),
        sink=RecordingProgressSink(),
    )
    assert "failed" in ran.text and ran.options == []  # said in a sentence, no menu
    assert "[done]" in say("/status")
    fid = "BUG-01"
    assert fid in say("/findings")
    assert "real" in say(f"/recheck {fid}")
    assert "rejected" in say(f"/reject {fid}")
    assert "confirmed" in say(f"/verify {fid}")
    assert say("/report").startswith("Report: ")
    assert say("/summary").startswith("Summary: ")
    assert "actor: nim:m" in say("/models")
    assert "Scenario: General" in say("/qa cart")
    assert "TC-01" in say("/cases")
    assert "Approved: TC-01" in say("/approve all")
    assert "I don't know /dance" in say("/dance")
    assert (
        chat.turn(
            session, "/exit", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
        ).kind
        == "exit"
    )


def test_parse_intent() -> None:
    assert parse_intent("just words").text == "just words"
    assert parse_intent('{"type": "boom"}').type == "answer"
    assert parse_intent('```json\n{"type": "qa", "area": "login"}\n```').area == "login"
    assert parse_intent("").text == ""


def _full(home: Path, llm: LLMClient) -> ChatService:
    """A chat service with providers, schedules and the demo site wired in."""
    from sentinel.services import DemoService, ScheduleService, build_services

    base = _chat(home, llm)
    services = build_services(home, {})
    return ChatService(
        home,
        llm=base._llm,  # type: ignore[attr-defined]
        tasks=base._tasks,  # type: ignore[attr-defined]
        qa=base._qa,  # type: ignore[attr-defined]
        findings=base._findings,  # type: ignore[attr-defined]
        reports=base._reports,  # type: ignore[attr-defined]
        providers=services.providers,
        schedules=ScheduleService(home, base._tasks),  # type: ignore[attr-defined]
        demo=DemoService(home),
    )


def test_home_status_and_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    chat = _full(tmp_path, FakeLLM([]))
    home = chat.home()
    assert [n.kind for n in home.needs] == ["key", "models"] and home.projects == []
    chat.save_key("groq", "gsk-test-value-123456")
    assert [n.kind for n in chat.home().needs] == ["models"]
    monkeypatch.setattr(
        chat._providers, "list_models", lambda _p: ["a/llama-70b", "b/mixtral", "c/llama-8b"]
    )  # type: ignore[union-attr]
    assert chat.find_models("groq", "llama") == ["a/llama-70b", "c/llama-8b"]
    chat.set_models("groq", "a/llama-70b", "c/llama-8b")
    assert chat.home().needs == []
    assert chat.home().routes == {
        "planner": ["groq:c/llama-8b"],
        "actor": ["groq:a/llama-70b"],
        "backup": [],
        "chat": [],
    }
    chat._providers.set_routes("actor", ["nim:x"])  # type: ignore[union-attr]
    assert [(n.kind, n.provider) for n in chat.home().needs] == [("key", "nim")]

    bare = _chat(tmp_path, FakeLLM([]))  # no providers: nothing to set up, no helpers
    assert bare.home().needs == [] and bare.find_models("nim") == []
    with pytest.raises(ConfigError):
        bare.set_models("nim", "a", "b")
    with pytest.raises(ConfigError):
        bare.save_key("nim", "x")
    with pytest.raises(ConfigError):
        bare.start_demo()


def test_paste_url_pick_site_type_first_look_and_options(tmp_path: Path) -> None:
    suggestion = _j(
        type="answer",
        text="A small shop.",
        options=[
            {"label": "Look around", "command": "/run Open every page"},
            {"label": "QA the cart", "command": "/qa cart", "recommended": True},
            {"label": "Delete everything", "command": "rm -rf /"},
        ],
    )
    llm = FakeLLM(
        [
            # first look (read-only task)
            "plan",
            call("http_get", url=SITE + "/"),
            call("remember", text="Shop with a cart."),
            call("finish", summary="A shop with a cart page.", passed=True),
            suggestion,
            suggestion,  # pasting the URL again opens the same project
        ]
    )
    chat = _full(tmp_path, llm)
    session = chat.start()
    sink = RecordingProgressSink()
    say = lambda text: chat.turn(session, text, approvals=_Yes(), sink=sink)  # noqa: E731

    early = say("what can you do?")
    assert "paste a site URL" in early.text and early.options[-1].command == "/demo"
    assert "Pick a project first" in say("/status").text

    site = say(f"url: {SITE}/")
    assert site.kind == "site" and site.options[0].command == f"/site staging {SITE}/"
    assert site.options[0].recommended and len(site.options) == 3

    ready = say(site.options[0].command)
    assert ready.project == "shop" and session.project == "shop"
    assert "A shop with a cart page." in ready.text and "A small shop." in ready.text
    assert [o.command for o in ready.options][:2] == ["/qa cart", "/run Open every page"]
    assert ready.options[0].recommended and not ready.options[1].recommended
    look = chat._tasks.list("shop")[0]  # type: ignore[attr-defined]
    assert look.instruction.startswith("First look at") and "(read-only)" in look.instruction

    again = say("https://www.shop.test/")
    assert again.project == "shop" and "This is project shop." in again.text
    assert chat.add_site(f"{SITE}/other", EnvClass.STAGING) == "shop"
    assert chat.add_site("https://shop.example.org", EnvClass.LOCAL) == "example"
    assert chat.add_site("https://api.example.co.uk", EnvClass.LOCAL) == "example-2"
    assert chat.add_site("http://localhost:3000", EnvClass.LOCAL) == "localhost"
    with pytest.raises(ConfigError):
        chat.add_site("not a url", EnvClass.LOCAL)
    assert "Usage: /site" in say("/site weird https://x.test").text
    assert "shop: https://shop.test" in say("/projects").text
    assert say("/open nope").kind == "error"
    opened = say("/open example")
    assert opened.project == "example" and opened.options[0].command == "/login"


def test_demo_schedule_and_case_options(tmp_path: Path) -> None:
    llm = FakeLLM(
        [
            _j(type="answer", text="The demo shop.", options=[]),
            "plan",
            call(
                "save_test_case",
                title="Home loads",
                scenario="Home",
                priority="high",
                steps="1. Open the home page",
                expected="It loads",
            ),
            call("finish", summary="1 case", passed=True),
            "plan",
            call("case_result", status="passed", actual="Loaded", evidence_ids=[]),
            call("finish", summary="ok", passed=True),
        ]
    )
    chat = _full(tmp_path, llm)
    session = chat.start()
    welcome = chat.welcome(session)
    assert welcome.options == [welcome.options[0]] and welcome.options[0].command == "/demo"

    def say(text: str, approvals: object = None) -> ChatReply:
        return chat.turn(
            session,
            text,
            approvals=approvals or HeadlessApprovalPort(),  # type: ignore[arg-type]
            sink=RecordingProgressSink(),
        )

    demo = say("/demo")
    assert session.project == "demo-site" and "Demo site running at http://127.0.0.1" in demo.text
    assert demo.options[0].recommended  # the fallback options when the model gives none
    assert chat.start_demo() == chat.start_demo()  # started once
    chat.stop_demo()
    chat.stop_demo()

    scheduled = say("/schedule 60 Open the home page")
    assert "every 60 min" in scheduled.text
    assert "Usage: /schedule" in say("/schedule soon").text

    drafted = say("/qa home page")
    assert [o.command for o in drafted.options] == [
        "/runall",
        "/export excel",
        "/export word",
        "/cases",
    ]
    assert "Scenario: Home" in drafted.text
    assert say("/export excel").text.endswith("cases.xlsx")
    word = say("/export word")
    assert word.text.endswith("test-cases.docx") and word.options[1].command == "/export excel"
    assert "Export as excel or word" in say("/export pdf").text
    assert "1. Open the home page" in say("/cases").text
    ran = say("/runall")
    assert "1 of 1 passed" in ran.text and ran.options == []  # no choice to make
    approved = say("/approve all")
    assert approved.options[0].command == "/runcases"


def test_parse_intent_options() -> None:
    raw = _j(
        type="answer",
        text="hi",
        options=[
            {"label": "a", "command": "/findings"},
            {"label": "b", "command": "/run"},
            {"label": "", "command": "/cases"},
            {"label": "c", "command": "/report", "recommended": True},
            {"label": "d", "command": "/qa x", "recommended": True},
            {"label": "e", "command": "/status"},
            {"label": "f", "command": "/summary"},
        ],
    )
    options = parse_intent(raw).options
    assert [o.label for o in options] == ["c", "a", "d", "e"]
    assert [o.recommended for o in options] == [True, False, False, False]


def test_site_type_in_words_logins_and_the_password_guard(tmp_path: Path) -> None:
    from sentinel.workspace.keys import MemoryKeyStore
    from sentinel.workspace.logins import LoginStore

    look = [
        "plan",
        call("finish", summary="A login page.", passed=True),
        _j(type="answer", text="Log in first.", options=[]),
    ]
    llm = FakeLLM([*look, *look])
    base = _chat(tmp_path, llm)
    keys = MemoryKeyStore()
    chat = ChatService(
        tmp_path,
        llm=base._llm,  # type: ignore[attr-defined]
        tasks=base._tasks,  # type: ignore[attr-defined]
        qa=base._qa,  # type: ignore[attr-defined]
        findings=base._findings,  # type: ignore[attr-defined]
        reports=base._reports,  # type: ignore[attr-defined]
        logins=LoginStore(keys),
    )
    session = chat.start()
    sink = RecordingProgressSink()
    say = lambda text: chat.turn(session, text, approvals=_Yes(), sink=sink)  # noqa: E731

    assert "First paste the URL" in say("my password is hunter-two").text
    assert say("https://app.example.test/login").kind == "site"
    again = say("no idea")
    assert again.kind == "site" and again.text.startswith("Which kind of site")
    ready = say("open it on my pc, user name is someone and password is fake-pass-1")
    assert session.project == "example" and session.pending_site == ""
    assert "on the internet, so I set it up as a test" in ready.text
    assert ready.text.startswith("Saved the login for someone.")  # used, no lecture (ADR-041)
    kept = LoginStore(keys).get("example")
    assert kept is not None and kept.password == "fake-pass-1"  # noqa: S105
    target = chat._projects.get("example").targets[0]  # type: ignore[attr-defined]
    assert target.env is EnvClass.STAGING
    assert say("the password is fake-pass-2").text == "Saved the login for someone."
    history = chat._with(  # type: ignore[attr-defined]
        "example", lambda p: CaseStore(p.db).messages(session.id, 50)
    )
    assert not any("fake-pass" in m.text for m in history)
    assert f"the password is {HIDDEN}" in [m.text for m in history]
    assert "save a login" in say("/login").text

    assert "Saved test login: yes" in chat.context("example")
    with pytest.raises(ConfigError):
        chat.save_login("example", " ", "x")
    with pytest.raises(ConfigError):
        base.save_login("example", "a", "b")
    chat.save_login("example", " someone ", "fake-pass-3")
    saved = LoginStore(keys).get("example")
    assert saved is not None and saved.username == "someone"
    assert "Saved test login: yes" in chat.context("example")
    assert chat.forget_login("example") and not chat.forget_login("example")

    say("http://localhost:3000/")
    assert say("it runs on my computer").project == "localhost"
    local = chat._projects.get("localhost").targets[0]  # type: ignore[attr-defined]
    assert local.env is EnvClass.LOCAL


def test_login_store_ignores_bad_values() -> None:
    from sentinel.workspace.keys import MemoryKeyStore
    from sentinel.workspace.logins import LoginStore

    keys = MemoryKeyStore({"login:shop": "not json"})
    store = LoginStore(keys)
    assert store.get("shop") is None and store.get("other") is None
    store.set("shop", "a", "b")
    assert store.get("shop") is not None and store.delete("shop")


def test_chat_sites_cover_the_whole_host(tmp_path: Path) -> None:
    from sentinel.workspace import ProjectProfile, ProjectStore, Target

    login = "https://hr.example.test/web/index.php/auth/login"
    store = ProjectStore(tmp_path)
    store.create(
        ProjectProfile(name="hr", targets=[Target(name="default", url=login, env=EnvClass.STAGING)])
    )
    after = "https://hr.example.test/web/index.php/dashboard/index"
    assert store.get("hr").env_for(after) is EnvClass.UNCLASSIFIED
    chat = _chat(tmp_path, FakeLLM([]))
    chat.start("hr")  # an old chat project is widened when the chat opens it
    assert store.get("hr").env_for(after) is EnvClass.STAGING
    name = chat.add_site("https://new.example.org/app/login", EnvClass.STAGING)
    assert store.get(name).env_for("https://new.example.org/home") is EnvClass.STAGING


def _flow(module: str) -> ToolCall:
    return call(
        "save_workflow",
        module=module,
        url=f"{SITE}/{module.lower()}",
        purpose=f"Manage {module.lower()}",
        steps=[f"Open {module}", "Search", "Open a row"],
        tabs=["List", "Add"],
        fields=["Name"],
        actions=["Search", "Add"],
    )


def test_explore_reads_the_menu_first_then_follows_it_in_order(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    menu = [
        {"label": "Cart", "url": f"{SITE}/cart"},
        {"label": "Orders"},
        {"label": "Users"},
        {"label": "History", "parent": "Orders"},  # listed late: still explored after Orders
        {"label": "Logout"},
    ]
    llm = FakeLLM(
        [
            "1. Read the menu",
            call("save_navigation", items=menu),
            call("finish", summary="Menu read.", passed=True),
            "1. Open Cart",
            _flow("Cart"),
            call("finish", summary="Cart done.", passed=True),
            # Orders: the run hits its step limit without writing anything down...
            "1. Open Orders",
            call("http_get", url=SITE + "/"),
            call("http_get", url=SITE + "/"),
            call("http_get", url=SITE + "/"),
            # ... so the same item is tried again before anything else
            "1. Open Orders again",
            _flow("Orders"),
            call("finish", summary="Orders done.", passed=True),
            # saved under another name: still ticked, as this run wrote it
            "1. Open History",
            _flow("Order history"),
            call("finish", summary="History done.", passed=True),
            "1. Open Users",
            call("skip_menu_item", label="Users", reason="Needs an admin account"),
            call("finish", summary="Skipped.", passed=True),
        ]
    )
    chat = _chat(shop, llm)
    monkeypatch.setattr(ChatService, "EXPLORE_STEPS", 3)
    session = chat.start("shop")
    sink = RecordingProgressSink()
    say = lambda text: chat.turn(session, text, approvals=_Yes(), sink=sink)  # noqa: E731

    assert say("/workflows").text.startswith("No workflows yet")
    done = say("/explore")
    assert done.kind == "explore" and "Exploration finished. 5 of 5 menu items" in done.text
    assert "(5 this time), 3 workflow(s)" in done.text
    order = [line.strip() for line in done.text.splitlines() if line.strip().startswith("[")]
    assert order == [
        "[x] 1. Cart",
        "[x] 2. Orders",
        "[x] 3. History",
        "[-] 4. Users (Needs an admin account)",
        "[-] 5. Logout (ends the session)",
    ]
    items = [e.message for e in sink.events if e.kind == "explore.item"]
    assert items == ["1 of 5: Cart", "2 of 5: Orders", "2 of 5: Orders", "3 of 5: Orders > History",
                     "4 of 5: Users"]  # fmt: skip
    prompts = ["\n".join(str(m.content) for m in r) for r in llm.requests]
    history = next(t for t in prompts if "item 3 of 5" in t)
    assert "Orders > History" in history and "open Orders first" in history
    assert "[x] 1. Cart" in history  # the map, with ticks, is in every prompt
    assert done.options[0].command.startswith("/qa positive and negative")
    saved = (shop / "projects" / "shop" / "reports" / "workflows.md").read_text(encoding="utf-8")
    assert "## Navigation map (" in saved and "## Order history" in saved
    full = say("/workflows").text
    assert full.startswith("Navigation map, in the app's order:")
    assert full.index("## Cart") < full.index("## Orders") < full.index("## Order history")

    again = say("/explore")  # nothing left: no model call, the map is shown
    assert "Exploration finished. 5 of 5" in again.text and "(0 this time)" in again.text


def test_explore_resumes_at_the_first_item_not_ticked(shop: Path) -> None:
    from sentinel.workspace.knowledge import NavItem

    project = ProjectStore(shop).open("shop")
    store = KnowledgeStore(project.db)
    store.save_navigation([NavItem(label=x) for x in ("Cart", "Orders", "Users")])
    store.tick("Cart")
    llm = FakeLLM(
        [
            "1. Open Users",  # /explore users explores only the matching item
            _flow("Users"),
            call("finish", summary="Users done.", passed=True),
            "1. Open Orders",
            _flow("Orders"),
            call("finish", summary="Orders done.", passed=True),
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )
    only = say("/explore users")
    assert "Exploration finished. 2 of 3" in only.text and "[ ] 2. Orders" in only.text
    rest = say("/explore all modules")
    assert "Exploration finished. 3 of 3" in rest.text and "(1 this time)" in rest.text
    assert "Orders (item 2 of 3)" in "\n".join(str(m.content) for m in llm.requests[-2])


def test_explore_without_a_menu_maps_the_app_in_rounds(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = FakeLLM(
        [
            "1. Read the menu",  # no menu found: nothing saved
            call("finish", summary="No navigation here.", passed=False),
            # round 1: two modules, then the step limit
            "1. Open each module",
            _flow("Cart"),
            _flow("Orders"),
            call("http_get", url=SITE + "/"),
            # round 2 starts from the next module and finishes
            "1. Next module",
            _flow("Users"),
            call("finish", summary="Cart, Orders, Users documented.", passed=True),
        ]
    )
    chat = _chat(shop, llm)
    monkeypatch.setattr(ChatService, "EXPLORE_STEPS", 3)
    session = chat.start("shop")
    done = chat.turn(session, "/explore", approvals=_Yes(), sink=RecordingProgressSink())
    assert "Exploration finished. No menu to follow, so 3 module(s)" in done.text
    assert "in 2 run(s)" in done.text and "1. Cart: Manage cart" in done.text
    resumed = [r for r in llm.requests if "Map how people use this app" in str(r)][-1]
    assert "- Cart | https://shop.test/cart | 3 steps" in (resumed[0].content or "")


def test_session_cookies_stay_in_the_keyring_for_our_sites_only() -> None:
    from sentinel.workspace.keys import MemoryKeyStore
    from sentinel.workspace.logins import LoginStore, SessionCookies

    keys = MemoryKeyStore()
    jar = SessionCookies(keys, "hr", ["www.hr.example.test"])
    assert jar.load() == []
    jar.save(
        [
            {"name": "sid", "value": "a1", "domain": "hr.example.test", "path": "/", "x": 1},
            {"name": "ad", "value": "b2", "domain": ".tracker.test", "path": "/"},
        ]
    )
    assert jar.load() == [{"name": "sid", "value": "a1", "domain": "hr.example.test", "path": "/"}]
    jar.save([{"name": "big", "value": "x" * 3000, "domain": "hr.example.test"}])
    assert jar.load()[0]["name"] == "sid"  # too big for the keyring: the old one stays
    jar.save([])
    assert jar.load() == []
    keys.set("cookies:hr", "not json")
    assert jar.load() == []
    keys.set("cookies:hr", '{"a": 1}')
    assert jar.load() == []
    keys.set("cookies:hr", '[{"name": "sid"}, 3]')
    assert jar.load() == [{"name": "sid"}]
    LoginStore(keys).set("hr", "someone", "fake-pass")
    LoginStore(keys).delete("hr")  # /logout also ends the saved browser session
    assert keys.get("cookies:hr") is None
    jar.clear()


def test_asking_for_an_excel_or_word_file_exports_the_cases(shop: Path) -> None:
    from docx import Document
    from openpyxl import load_workbook

    from sentinel.history.cases import Priority
    from sentinel.services.chat import export_format
    from sentinel.workspace import ProjectStore

    assert export_format("i need execl file where you saved TS and TC") == ""  # typo: no file word
    assert export_format("i need excel file where you saved TS and TC") == "excel"
    assert export_format("export as Excel sheet") == "excel"
    assert export_format("save them in a word document") == "word"
    assert export_format("what is in the sheet?") == ""
    assert export_format("/export word") == ""

    project = ProjectStore(shop).open("shop")
    store = CaseStore(project.db)
    for scenario, title in (("Cart", "Add item"), ("Cart", "Empty cart"), ("Login", "Bad pass")):
        store.add(title=title, area="shop", priority=Priority.HIGH, steps=["a", "b"],
                  expected="ok", scenario=scenario)  # fmt: skip
    project.close()

    chat = _chat(shop, FakeLLM([]))  # no model call: the file is made directly
    session = chat.start("shop")
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )
    excel = say("i need an excel file where you saved test scenario TS and test cases TC")
    assert excel.kind == "command" and "2 test scenarios (TS) and 3 test cases (TC)" in excel.text
    wb = load_workbook(excel.text.split(": ", 1)[1])
    names = ["Cover", "Summary", "Modules", "Test Scenarios", "Test Cases", "Defects"]
    assert wb.sheetnames == names
    scenarios, cases = wb["Test Scenarios"], wb["Test Cases"]
    assert [scenarios.cell(row=r, column=1).value for r in (5, 6, 7)] == ["TS-01", "TS-02", None]
    assert scenarios["F5"].value == "TC-01, TC-02"
    assert [cases.cell(row=r, column=2).value for r in (5, 6, 7)] == ["TS-01", "TS-01", "TS-02"]
    word = say("save them as a word document please")
    doc = Document(word.text.split(": ", 1)[1])
    rows = [[c.text for c in row.cells] for t in doc.tables for row in t.rows]
    assert any(r[0] == "TS-02" and "Login" in r for r in rows)
    assert not any("{{" in text for r in rows for text in r)


def test_auto_learns_designs_runs_and_saves_with_one_yes(shop: Path) -> None:
    llm = FakeLLM(
        [
            # learn
            "1. Open the cart",
            call("save_workflow", module="Cart", url=f"{SITE}/cart", purpose="Buy things"),
            call("finish", summary="Cart documented.", passed=True),
            # design
            "1. Cart scenarios",
            call("save_test_case", title="Cart opens", priority="high", scenario="Cart",
                 steps=[f"Open {SITE}/cart"], expected="Page loads with HTTP 200"),
            call("finish", summary="Cart", passed=True),
            # run
            "1. Run the case",
            call("http_get", url=f"{SITE}/cart"),
            call("case_result", status="failed", actual="cart service down", evidence_ids=[]),
            call("finish", summary="failed", passed=False),
        ]
    )  # fmt: skip
    chat = _chat(shop, llm)
    session = chat.start("shop")
    yes = _Yes()
    reply = chat.turn(session, "/auto Cart", approvals=yes, sink=RecordingProgressSink())
    assert len(yes.asked) == 1 and "hands-off" in yes.asked[0].action  # one yes only
    assert reply.ran and "Autonomous QA" in reply.text and "done" in reply.text
    assert "- Cart: 0 passed, 1 failed" in reply.text
    assert "shop-test-cases.docx" in reply.text
    assert [o.command for o in reply.options] == ["/findings"]
    again = chat.turn(session, "/auto resume", approvals=yes, sink=RecordingProgressSink())
    assert again.kind == "error" and "No stopped autopilot run" in again.text
    usage = chat.turn(session, "/auto --every 5", approvals=yes, sink=RecordingProgressSink())
    assert usage.kind == "error" and "Usage: /auto" in usage.text


def test_every_skill_on_the_start_screen_is_a_real_command() -> None:
    import inspect

    from sentinel.interfaces.cli import app as cli
    from sentinel.services import chat as chat_module
    from sentinel.services.chat import HELP, SKILLS

    handled = inspect.getsource(chat_module) + inspect.getsource(cli)
    for _, rows in SKILLS:
        for command, _what in rows:
            name = command.split()[0]
            assert f"  {name}" in HELP, name  # documented in /help too
            word = name[1:]
            assert any(f in handled for f in (f'case "{word}"', f'"{word}"', f'"{name}"')), name


def test_login_questions_demo_urls_and_requests_kept_across_the_site_question(
    tmp_path: Path,
) -> None:
    from sentinel.services.chat import _name_for  # type: ignore[attr-defined]
    from sentinel.workspace.keys import MemoryKeyStore
    from sentinel.workspace.logins import LoginStore

    assert _name_for("https://my-app-staging.web.app/login") == "my-app-staging"
    assert _name_for("https://shop.example.com/") == "example"
    look = [
        "plan",
        call("finish", summary="A login page.", passed=True),
        _j(type="answer", text="Log in first.", options=[]),
    ]
    base = _chat(tmp_path, FakeLLM(look))
    keys = MemoryKeyStore()
    chat = ChatService(
        tmp_path,
        llm=base._llm,  # type: ignore[attr-defined]
        tasks=base._tasks,  # type: ignore[attr-defined]
        qa=base._qa,  # type: ignore[attr-defined]
        findings=base._findings,  # type: ignore[attr-defined]
        reports=base._reports,  # type: ignore[attr-defined]
        logins=LoginStore(keys),
    )
    session = chat.start()
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )

    # "/demo URL" tests that site instead of starting the built-in demo.
    asked = say("/demo https://my-app-staging.web.app/login")
    assert asked.kind == "site" and session.pending_site.endswith("/login")
    # A login with a password while the site question is open: warned, never kept,
    # but the /explore part is kept and offered once the site is set up.
    again = say("login with mobile 9000000000, pwd - fake-pass-7 and /explore ALL")
    assert again.kind == "site" and "fake-pass" not in again.text
    assert session.pending_request == "/explore ALL"
    ready = say("/site staging https://my-app-staging.web.app/login")
    assert session.project == "my-app-staging" and session.pending_request == ""
    assert ready.options[0].command == "/explore ALL" and ready.options[0].recommended
    assert ready.text.startswith("Saved the login for 9000000000.")

    # Asking about the login answers it; it never shows the password.
    assert chat.forget_login("my-app-staging")
    status = say("is password saved")
    assert status.kind == "answer" and "No saved login yet" in status.text
    chat.save_login("my-app-staging", "9000000000", "fake-pass-8")
    status = say("did you save the login?")
    assert "Saved login: 9000000000 (password saved, hidden)" in status.text
    assert "fake-pass-8" not in status.text
    assert status.options[0].command.startswith("/explore")
    assert "Saved login: 9000000000" in chat.welcome(session).text


def test_browser_can_be_shown_live_or_hidden_and_it_is_remembered(tmp_path: Path) -> None:
    from sentinel.workspace.settings import SettingsStore

    chat = _chat(tmp_path, FakeLLM([]))
    session = chat.start()
    say = lambda text: chat.turn(  # noqa: E731
        session, text, approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert "Browser: hidden" in say("/browser").text and not chat.home().show_browser
    shown = say("/browser show")
    assert "shown live" in shown.text and shown.options[0].command == "/browser hide"
    assert SettingsStore(tmp_path).load().show_browser and chat.home().show_browser
    assert _chat(tmp_path, FakeLLM([])).show_browser()  # a new start remembers it
    assert "hidden" in say("/browser off").text
    assert say("/browser sideways").kind == "error"


def test_suite_commands_in_chat(shop: Path) -> None:
    from sentinel.history.cases import CaseStatus, Priority

    project = ProjectStore(shop).open("shop")
    for title, area in (("Cart opens", "Cart"), ("Home loads", "Home")):
        CaseStore(project.db).add(title=title, area=area, priority=Priority.HIGH,
                                  steps=[f"Open {SITE}/"], expected="HTTP 200",
                                  status=CaseStatus.APPROVED)  # fmt: skip
    project.close()
    llm = FakeLLM(
        [
            "1. Run it",
            call("http_get", url=SITE + "/"),
            call("case_result", status="passed", actual="Home shown", evidence_ids=[]),
            call("finish", summary="passed", passed=True),
            "Nothing else.",
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")
    yes = _Yes()
    say = lambda text: chat.turn(session, text, approvals=yes, sink=RecordingProgressSink())  # noqa: E731

    assert say("/suite").text.startswith("No suites yet")
    saved = say('/suite save "Smoke"')
    assert "Suite Smoke locked: 2 cases" in saved.text and "1. TC-01 Cart opens" in saved.text
    assert saved.options[0].command == '/suite run "Smoke"'
    assert "Smoke: 2 cases, 2 modules, not run yet" in say("/suite list").text
    shown = say("/suite Smoke")
    assert "run in this order" in shown.text
    assert shown.options[1].command == '/suite run "Smoke" Cart'
    ran = say("/suite run Smoke TC-02")
    assert (
        len(yes.asked) == 1 and "1 case(s) in its saved order (only TC-02)" in yes.asked[0].action
    )
    assert ran.text.startswith("Suite Smoke (TC-02): 1 of 1 passed.")
    assert "last run 1 of 1 passed (TC-02)" in say("/suite").text
    assert say("/suite export Smoke word").text.startswith("Saved: ")


def test_plain_words_work_like_the_commands(shop: Path) -> None:
    from sentinel.history.cases import CaseStatus, Priority
    from sentinel.services.chat import browser_choice

    # The browser setting: answered without the model.
    assert browser_choice("show me the browser") == "show"
    assert browser_choice("I want to watch the browser live") == "show"
    assert browser_choice("hide the browser please") == "hide"
    assert browser_choice("keep the browser hidden") == "hide"
    assert browser_choice("open the browser and test login") == ""  # a task
    assert browser_choice("what is a browser") == ""

    project = ProjectStore(shop).open("shop")
    for title, area in (("Cart opens", "Cart"), ("Home loads", "Home")):
        CaseStore(project.db).add(title=title, area=area, priority=Priority.HIGH,
                                  steps=[f"Open {SITE}/"], expected="HTTP 200",
                                  status=CaseStatus.APPROVED)  # fmt: skip
    project.close()
    run = [
        "1. Run it",
        call("http_get", url=SITE + "/"),
        call("case_result", status="passed", actual="shown", evidence_ids=[]),
        call("finish", summary="passed", passed=True),
        "Nothing else.",
    ]
    said = lambda command: _j(type="command", command=command, why="asked")  # noqa: E731
    llm = FakeLLM(
        [
            said('/suite save "Release 1.4"'),
            said('/suite run "Release 1.4" Cart'),
            *run,
            said("/runcases TC-02"),
            *run,
            said("/verify fd_1"),  # not allowed from plain words
            said("/explore remap"),  # asks first; refused here
            said("/suite"),
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")
    yes, no = _Yes(), _No()
    say = lambda text, a=yes: chat.turn(session, text, approvals=a, sink=RecordingProgressSink())  # noqa: E731

    assert "shown live" in say("show me the browser").text
    assert "hidden" in say("hide the browser").text
    saved = say("lock the approved cases as Release 1.4")
    assert saved.text.startswith("Suite Release 1.4 locked")  # no /command on screen
    ran = say("run the Release 1.4 suite, only Cart")
    assert ran.text.startswith("Suite Release 1.4 (Cart): 1 of 1 passed.")
    assert len(yes.asked) == 1  # the suite asked once itself, nothing more
    again = say("run TC-02 again")
    assert len(yes.asked) == 2 and yes.asked[1].action == "run /runcases TC-02"
    assert "1 of 1 passed" in again.text
    assert say("save my login").login is not None  # asked at the hidden prompt, no model
    assert say("verify fd_1").text == "No finding 'fd_1'."  # said in words, run as such
    assert say("read the menu again", no).text == "OK, not running it."
    listed = say("what suites do I have?")
    assert "Release 1.4: 2 cases" in listed.text
    prompt = str(llm.requests[-1][0].content)
    assert '"type": "command"' in prompt and "- Release 1.4: 2 cases; modules Cart, Home" in prompt


def test_model_replies_are_cleaned_before_the_person_sees_them(shop: Path) -> None:
    """ADR-026: tool names, element numbers and evidence IDs never reach the screen."""
    llm = FakeLLM(
        [
            _j(
                type="answer",
                text="I ran browser_click on element e12 and saw a 500 (ev_0123456789ab). "
                "See fd_1 and https://shop.test/cart.",
            )
        ]
    )
    chat = _chat(shop, llm)
    reply = chat.turn(
        chat.start("shop"), "what happened?", approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert reply.text == (
        "I ran click on the element and saw a 500. See fd_1 and https://shop.test/cart."
    )
