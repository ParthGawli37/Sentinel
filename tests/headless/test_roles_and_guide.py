"""One login per role, the check as each role, the site guide and answers from it
(ADR-033), headless."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from sentinel.llm import FakeLLM, LLMClient, Message
from sentinel.llm.fake import call
from sentinel.policy import EnvClass, Permission
from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressSink, RecordingProgressSink
from sentinel.reporting.findings import FindingStore
from sentinel.services import ChatService, FindingsService, QAService, ReportService, TaskService
from sentinel.services.chat import LoginAsk, mask_inline_login, parse_inline_login
from sentinel.services.guide import GuideService
from sentinel.services.investigate import InvestigateService
from sentinel.services.tasks import role_of
from sentinel.tools import ScreenTracker, Toolkit, common_tools, finish_tool
from sentinel.tools.contract import ToolContext, ToolOutput, ToolSpec
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.logins import LoginStore, SessionCookies
from sentinel.workspace.profiles import Project, ProjectProfile, ProjectStore, Target

SITE = "https://shop.test"


class _Yes:
    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        return ApprovalDecision.ALLOW


class _Open(BaseModel):
    url: str


def _open_tool(project: Project, seen: list[str]) -> ToolSpec:
    """A page opener whose answer depends on the role the run signs in as."""

    def open_(a: _Open, _ctx: ToolContext) -> ToolOutput:
        seen.append(project.role)
        path = a.url.removeprefix(SITE) or "/"
        if path == "/admin" and project.role != "Admin":
            return ToolOutput(
                observation=f"Now on page: 'Forbidden' at {a.url}\nHTTP status: 500", ok=False
            )
        title = {"/": "Home", "/admin": "Admin"}.get(path, path)
        return ToolOutput(observation=f"Now on page: '{title}' at {a.url}")

    return ToolSpec(
        "browser_open", "Open a URL.", _Open, Permission.READ, lambda a: str(a.url), open_
    )


def _build(home: Path, llm: LLMClient, keys: MemoryKeyStore, seen: list[str]) -> ChatService:
    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    def tools(p: Project) -> Toolkit:
        return Toolkit(
            [
                _open_tool(p, seen),
                *common_tools(ScreenTracker(), KnowledgeStore(p.db), FindingStore(p.db)),
                finish_tool(),
            ]
        )

    logins = LoginStore(keys)
    tasks = TaskService(
        home,
        llm=factory,
        tools=tools,
        project_secrets=lambda name: logins.passwords(name, ProjectStore(home).get(name).roles),
    )
    qa = QAService(home, tasks)
    guide = GuideService(home)
    return ChatService(
        home,
        llm=factory,
        tasks=tasks,
        qa=qa,
        findings=FindingsService(home),
        reports=ReportService(home),
        logins=logins,
        investigate=InvestigateService(home, tasks, qa, guide=guide.build),
        guide=guide,
    )


def _pass(role: str) -> list[object]:
    steps: list[object] = [
        "plan",
        call("browser_open", url=SITE + "/"),
        call("browser_open", url=SITE + "/admin"),
    ]
    if role == "Admin":
        steps.append(
            call(
                "save_workflow",
                module="Admin",
                url=SITE + "/admin",
                purpose="Set up the shop's staff and their access.",
                steps=["Open Admin", "Pick a staff member", "Change their access"],
                roles=["Admin"],
                rules=["Email is required"],
            )
        )
    steps.append(call("finish", summary=f"Checked as {role}.", passed=True))
    return steps


def test_role_logins_check_as_each_role_access_table_and_guide(tmp_path: Path) -> None:
    ProjectStore(tmp_path).create(
        ProjectProfile(
            name="shop", targets=[Target(name="default", url=SITE + "/", env=EnvClass.STAGING)]
        )
    )
    keys = MemoryKeyStore()
    seen: list[str] = []
    answer = '{"type": "answer", "text": "1. Open Admin 2. Pick a staff member. Only Admin."}'
    llm = FakeLLM([*_pass("Admin"), *_pass("Tenant"), answer])  # type: ignore[list-item]
    chat = _build(tmp_path, llm, keys, seen)

    # One saved login per role; the role names are in the profile, the logins in the keyring.
    assert not chat.has_login("shop")
    chat.save_login("shop", "boss@shop.test", "admin-pass-1", "Admin")
    chat.save_login("shop", "flat12@shop.test", "tenant-pass-1", " Tenant ", pick="Resident")
    assert chat.roles("shop") == ["Admin", "Tenant"] and chat.has_login("shop")
    assert keys.get("login:shop:admin") and keys.get("login:shop:tenant")
    tenant = LoginStore(keys).get("shop", "Tenant")
    assert tenant is not None and (tenant.role, tenant.pick) == ("Tenant", "Resident")
    line = chat.login_line("shop")
    assert line.startswith("Saved logins: Admin: boss@shop.test (password saved, hidden)")
    assert "pass-1" not in line
    session = chat.start("shop")
    warned = chat.turn(
        session, "it is tenant-pass-1", approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert "don't type passwords" in warned.text
    assert SessionCookies(keys, "shop", ["shop.test"], "Tenant")._name == "cookies:shop:tenant"  # type: ignore[attr-defined]

    # The check runs once as each role, each with its own login and session.
    sink = RecordingProgressSink()
    got = chat.turn(session, "/investigate", approvals=_Yes(), sink=sink)
    assert seen == ["Admin", "Admin", "Tenant", "Tenant"]
    assert any(e.message == "Checking it as Tenant" for e in sink.events)
    assert "Who can open what (Admin, Tenant):" in got.text
    assert "- Home: Admin opens, Tenant opens" in got.text
    assert "- Admin: Admin opens, Tenant error" in got.text
    assert "It is broken." in got.text or "with problems" in got.text  # Tenant got a 500
    assert "Site guide (what, why, how, whom):" in got.text
    tasks = chat._tasks.list("shop")  # type: ignore[attr-defined]
    assert {role_of(t.instruction) for t in tasks} == {"Admin", "Tenant"}

    # The guide: what / why / how / whom, and the access table.
    guide = GuideService(tmp_path).guide("shop")
    admin = guide.entries[0]
    assert (admin.module, admin.purpose) == ("Admin", "Set up the shop's staff and their access.")
    assert admin.steps[0] == "Open Admin" and admin.roles == ["Admin"]
    assert admin.rules == ["Email is required"]
    assert guide.roles == ["Admin", "Tenant"]
    html = Path(GuideService(tmp_path).build("shop")).read_text("utf-8")
    assert "Who can open what" in html and "Set up the shop&#39;s staff" in html
    assert "Email is required" in html

    # Questions are answered from the guide (it is in the model's context).
    reply = chat.turn(session, "how do I change a staff member's access?", approvals=_Yes(),
                      sink=RecordingProgressSink())  # fmt: skip
    assert reply.text.startswith("1. Open Admin")
    context: list[Message] = llm.requests[-1]
    system = context[0].content or ""
    assert "Site guide (what, why, how, whom):" in system and "1. Open Admin" in system
    assert "Admin (/admin): Admin opens, Tenant error" in system
    assert "one per role: Admin, Tenant" in system
    assert "tenant-pass-1" not in system
    assert "site-guide.html" in chat.turn(session, "/guide", approvals=_Yes(), sink=sink).text

    # Forget one role's login.
    assert chat.forget_login("shop", "Tenant") and chat.roles("shop") == ["Admin"]
    assert LoginStore(keys).get("shop", "Tenant") is None


def test_said_login_keeps_the_role(tmp_path: Path) -> None:
    ProjectStore(tmp_path).create(
        ProjectProfile(name="shop", targets=[Target(name="d", url=SITE, env=EnvClass.STAGING)])
    )
    llm = FakeLLM(['{"type": "command", "command": "/login Tenant", "why": "asked"}'])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")
    got = chat.turn(session, "add a Tenant login", approvals=_Yes(), sink=RecordingProgressSink())
    assert got.login == LoginAsk(role="Tenant")  # understood without the model
    said = chat.turn(
        session, "I'd like Tenant access", approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert said.login == LoginAsk(role="Tenant")  # the model said /login Tenant
    empty = GuideService(tmp_path).guide("shop")
    assert empty.entries == [] and empty.access == []
    assert "Nothing learned yet" in Path(GuideService(tmp_path).build("shop")).read_text("utf-8")


def test_login_saved_before_roles_is_kept_as_a_role(tmp_path: Path) -> None:
    """A login saved with plain /login becomes a role's login without typing it again."""
    ProjectStore(tmp_path).create(
        ProjectProfile(
            name="shop", targets=[Target(name="default", url=SITE + "/", env=EnvClass.STAGING)]
        )
    )
    keys = MemoryKeyStore()
    chat = _build(tmp_path, FakeLLM([]), keys, [])
    chat.save_login("shop", "root@shop.test", "root-pass-1")
    keys.set("cookies:shop", '[{"name": "sid"}]')
    assert chat.unnamed_login("shop") == "root@shop.test"
    assert "/login ROLE (e.g. /login Super Admin)" in chat.login_line("shop")
    assert chat.name_login("shop", " Super  Admin ", pick="Super Admin")
    assert chat.roles("shop") == ["Super Admin"] and chat.unnamed_login("shop") == ""
    moved = LoginStore(keys).get("shop", "Super Admin")
    assert moved is not None and moved.password == "root-pass-1"  # noqa: S105
    assert keys.get("cookies:shop:super-admin") and not keys.get("cookies:shop")
    assert not keys.get("login:shop")
    assert "Super Admin: root@shop.test" in chat.login_line("shop")
    assert not chat.name_login("shop", "Super Admin")  # nothing left to move

    # A plain login next to role logins: the screen says it has no role yet.
    chat.save_login("shop", "old@shop.test", "old-pass-1")
    assert "old@shop.test has no role yet" in chat.login_line("shop")
    assert not chat.name_login("shop", "Super Admin")  # that role already has one


def _shop(tmp_path: Path) -> None:
    ProjectStore(tmp_path).create(
        ProjectProfile(
            name="shop", targets=[Target(name="default", url=SITE + "/", env=EnvClass.STAGING)]
        )
    )


def test_logins_in_plain_words_and_loose_role_names(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys = MemoryKeyStore()
    chat = _build(tmp_path, FakeLLM([]), keys, [])
    for role in ("Super Admin", "Admin", "Society Manager", "Resident Owner", "Resident Tenant"):
        chat.save_login("shop", f"{role.lower().replace(' ', '.')}@shop.test", "pw-1234", role)
    match = chat.match_role
    assert match("shop", "admin") == "Admin" and match("shop", "SUPER  admin") == "Super Admin"
    assert (
        match("shop", "tenant") == "Resident Tenant" and match("shop", "owner") == "Resident Owner"
    )
    assert match("shop", "society mgr") == ""  # never a guess
    assert match("shop", "soc manager") == "Society Manager"
    assert match("shop", "resident") == "" and match("shop", "") == ""

    ask = chat.login_ask
    assert ask("shop", "save a login for Society Manager") == LoginAsk(role="Society Manager")
    assert ask("shop", "please add the tenant login") == LoginAsk(role="Resident Tenant")
    assert ask("shop", "add a login for gate keeper") == LoginAsk(role="Gate Keeper")
    assert ask("shop", "save my login") == LoginAsk()
    assert ask("shop", "remove the owner login") == LoginAsk(role="Resident Owner", forget=True)
    assert ask("shop", "is the admin login saved?") is None
    assert ask("shop", "add a product to the cart") is None

    session = chat.start("shop")
    reply = chat.turn(
        session, "save login for society manager", approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert reply.login == LoginAsk(role="Society Manager") and "hidden" in reply.text

    # Same login, another role: copied, nothing typed.
    same = chat.turn(
        session,
        "use the same login for Accounts as super admin",
        approvals=_Yes(),
        sink=RecordingProgressSink(),
    )
    assert "Saved: Accounts uses the Super Admin login" in same.text
    copied = LoginStore(keys).get("shop", "Accounts")
    assert copied is not None and copied.username == "super.admin@shop.test"
    assert chat.same_login("shop", "same login for Admin as nobody") is None


def test_options_change_from_turn_to_turn(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys = MemoryKeyStore()
    answers = [
        '{"type": "answer", "text": "Hi.", "options": [{"label": "Show findings", '
        '"command": "/findings", "recommended": true}, {"label": "Status", "command": "/status"}]}'
    ] * 3
    chat = _build(tmp_path, FakeLLM(answers), keys, [])  # type: ignore[arg-type]
    chat.save_login("shop", "t@shop.test", "pw-1234", "Tenant")
    session = chat.start("shop")
    first = chat.welcome(session)
    commands = [o.command for o in first.options]
    assert commands[0] == "/investigate Tenant" and sum(o.recommended for o in first.options) == 1
    a = chat.turn(session, "hello", approvals=_Yes(), sink=RecordingProgressSink())
    b = chat.turn(session, "hello again", approvals=_Yes(), sink=RecordingProgressSink())
    assert a.options[0].command == b.options[0].command == "/findings"  # the best one stays
    assert [o.command for o in a.options] != [o.command for o in b.options]
    assert "/status" not in [o.command for o in b.options]  # shown just before


def test_check_as_one_role_in_words(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys = MemoryKeyStore()
    seen: list[str] = []
    llm = FakeLLM(
        ['{"type": "investigate", "role": "tenant", "why": "asked"}', *_pass("Tenant")]  # type: ignore[list-item]
    )
    chat = _build(tmp_path, llm, keys, seen)
    chat.save_login("shop", "a@shop.test", "pw-admin-1", "Admin")
    chat.save_login("shop", "t@shop.test", "pw-tenant-1", "Resident Tenant")
    session = chat.start("shop")
    ProjectStore(tmp_path).update(
        ProjectStore(tmp_path)
        .get("shop")
        .model_copy(
            update={"targets": [Target(name="default", url=SITE + "/", env=EnvClass.STAGING)]}
        )
    )
    reply = chat.turn(session, "chek tenant pls", approvals=_Yes(), sink=RecordingProgressSink())
    assert reply.kind == "investigate", reply.text
    runs = chat._tasks.list("shop")  # type: ignore[attr-defined]
    assert [role_of(t.instruction) for t in runs if "Investigate" in t.instruction] == [
        "Resident Tenant"
    ]
    nobody = chat.turn(
        session, "/investigate gatekeeper", approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert "No saved login for the role 'gatekeeper'" in nobody.text


def test_a_login_written_in_one_line_never_reaches_the_model(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys = MemoryKeyStore()
    llm = FakeLLM([])
    chat = _build(tmp_path, llm, keys, [])
    chat.save_login("shop", "sm@shop.test", "pw-1234", "Society Manager")
    session = chat.start("shop")
    line = "use this society manager /login uid - demo@gmail.com pwd-12345678"
    reply = chat.turn(session, line, approvals=_Yes(), sink=RecordingProgressSink())
    assert "Saved the login for Society Manager: demo@gmail.com, password ********" in reply.text
    saved = LoginStore(keys).get("shop", "Society Manager")
    assert saved is not None and saved.username == "demo@gmail.com"
    assert saved.password == "12345678"  # noqa: S105
    assert llm.requests == []  # nothing went to the model
    project = ProjectStore(tmp_path).open("shop")
    try:
        from sentinel.history.cases import CaseStore

        kept = " ".join(m.text for m in CaseStore(project.db).messages(session.id))
    finally:
        project.close()
    assert "12345678" not in kept and "not kept here" in kept
    assert mask_inline_login(line).endswith("pwd-********")
    new = chat.turn(
        session, "resident owner user name - 9988776655, password - Abc@1234",
        approvals=_Yes(), sink=RecordingProgressSink(),
    )  # fmt: skip
    assert "Saved the login for Resident Owner: 9988776655" in new.text
    for words in (
        "is the password saved?",
        "test login with wrong password abc123",
        "check that a user with a wrong password abc123 sees an error",
    ):
        assert parse_inline_login(words) is None, words
