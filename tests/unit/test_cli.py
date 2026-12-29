import dataclasses
import io
from pathlib import Path

import pytest
from typer.testing import CliRunner

from sentinel import __version__
from sentinel.adapters.api.http import HttpAdapter
from sentinel.interfaces.cli import app as cli
from sentinel.llm import FakeLLM, LLMClient
from sentinel.llm.fake import call
from sentinel.ports import ProgressSink
from sentinel.services import (
    ChatService,
    QAService,
    ScheduleService,
    Services,
    TaskService,
    build_services,
)
from sentinel.tools import Toolkit, finish_tool, http_get_tool
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.logins import LoginStore
from tests.fake_maven import FakeMaven, sample_framework

runner = CliRunner()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SENTINEL_HOME", str(tmp_path))
    monkeypatch.setenv("SENTINEL_KEYRING", "off")
    for key in ("NVIDIA_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def _with_fake(
    monkeypatch: pytest.MonkeyPatch, home: Path, http: HttpAdapter, llm: FakeLLM
) -> None:
    base = build_services(home, {})

    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    tasks = TaskService(
        home, llm=factory, tools=lambda _p: Toolkit([http_get_tool(http), finish_tool()])
    )
    qa = QAService(home, tasks)
    chat = ChatService(
        home,
        llm=factory,
        tasks=tasks,
        qa=qa,
        findings=base.findings,
        reports=base.reports,
        providers=base.providers,
        logins=LoginStore(KEYS),
    )
    services = dataclasses.replace(
        base, tasks=tasks, schedules=ScheduleService(home, tasks), qa=qa, chat=chat
    )
    monkeypatch.setattr(cli, "_services", lambda headless=True: services)


KEYS = MemoryKeyStore()


def test_chat_login_is_asked_hidden_and_never_echoed(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    _with_fake(monkeypatch, home, http, FakeLLM([]))
    none = runner.invoke(cli.app, ["chat"], input="/login\n/exit\n")
    assert "Paste the site's URL first" in none.output
    out = runner.invoke(
        cli.app,
        ["chat", "-p", "demo"],
        input="/login\nsomeone\nfake-pass-9\n/logout\n/logout\n/login\n \nx\n/exit\n",
    )
    assert out.exit_code == 0, out.output
    assert "Login saved." in out.output and "fake-pass-9" not in out.output
    assert "Saved login removed." in out.output and "No saved login" in out.output
    assert "Both a user name and a password are needed." in out.output


def test_chat_login_role_keeps_the_login_saved_before(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    _with_fake(monkeypatch, home, http, FakeLLM([]))
    out = runner.invoke(
        cli.app,
        ["chat", "-p", "demo"],
        input="/login\nroot\nfake-pass-7\n/login Super Admin\n\n\n/logout Super Admin\n/exit\n",
    )
    assert out.exit_code == 0, out.output
    assert "Use the login already saved (root) as Super Admin?" in out.output
    assert "Kept as the Super Admin login." in out.output and "fake-pass-7" not in out.output
    assert "Super Admin: root" in " ".join(out.output.split())


def test_version() -> None:
    result = runner.invoke(cli.app, ["version"])
    assert result.exit_code == 0 and __version__ in result.output


def test_doctor_renders_a_table() -> None:
    result = runner.invoke(cli.app, ["doctor"])
    assert "Python" in result.output and result.exit_code in (0, 1)


def test_project_and_model_commands(home: Path) -> None:
    ok = runner.invoke(cli.app, ["project", "create", "shop", "--url", "https://shop.test"])
    assert ok.exit_code == 0, ok.output
    dup = runner.invoke(cli.app, ["project", "create", "shop"])
    assert dup.exit_code == 2 and "already exists" in dup.output
    t = runner.invoke(cli.app, ["project", "target", "-p", "shop", "api", "https://api.shop.test"])
    assert t.exit_code == 0
    assert runner.invoke(cli.app, ["project", "target", "-p", "x", "a", "https://a"]).exit_code == 2
    listing = runner.invoke(cli.app, ["project", "list"])
    assert "shop.test" in listing.output
    assert "missing" in runner.invoke(cli.app, ["providers"]).output
    assert runner.invoke(cli.app, ["models", "use", "actor", "nim:m1", "groq:m2"]).exit_code == 0
    assert "nim:m1 -> groq:m2" in runner.invoke(cli.app, ["models", "show"]).output
    assert runner.invoke(cli.app, ["models", "use", "actor", "bad"]).exit_code == 2
    assert runner.invoke(cli.app, ["models", "list", "groq"]).exit_code == 2
    no_key = runner.invoke(cli.app, ["run", "hello", "-p", "shop"])
    assert no_key.exit_code == 2 and "NVIDIA_API_KEY" in no_key.output


def test_run_status_show_logs_recover(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    llm = FakeLLM(
        [
            "1. open home",
            call("http_get", url="https://demo.test/"),
            call("http_get", url="https://other.test/"),
            call("finish", summary="Home works.", passed=True),
        ]
    )
    _with_fake(monkeypatch, home, http, llm)
    result = runner.invoke(cli.app, ["run", "check home", "-p", "demo"], input="n\n")
    assert result.exit_code == 0, result.output
    assert "Plan" in result.output and "Sentinel wants to fetch" in result.output
    assert "skipped: that site is not one of this project" in result.output
    assert "ev_" not in result.output and "http_get" not in result.output
    assert "DONE PASSED" in result.output
    task_id = result.output.split("task ")[-1].split(")")[0]

    assert task_id in runner.invoke(cli.app, ["status", "-p", "demo"]).output
    shown = runner.invoke(cli.app, ["show", task_id, "-p", "demo"])
    assert "http_response" in shown.output and "Home works." in shown.output
    assert "step.finished" in runner.invoke(cli.app, ["logs", task_id, "-p", "demo"]).output
    assert "Nothing to recover" in runner.invoke(cli.app, ["recover", "-p", "demo"]).output
    for cmd in (["status"], ["show", "x"], ["logs", "x"], ["recover"]):
        assert runner.invoke(cli.app, [*cmd, "-p", "nope"]).exit_code == 2


def test_run_failure_and_no_input(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    llm = FakeLLM(["plan", call("http_get", url="https://other.test/"), ""])
    _with_fake(monkeypatch, home, http, llm)
    result = runner.invoke(cli.app, ["run", "x", "-p", "demo", "--no-input"])
    assert result.exit_code == 1 and "nobody is here to say yes" in result.output


def test_report_findings_knowledge_commands(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    llm = FakeLLM(["plan", call("finish", summary="fine", passed=True)])
    _with_fake(monkeypatch, home, http, llm)
    out = runner.invoke(cli.app, ["run", "x", "-p", "demo"]).output
    task_id = out.split("task ")[-1].split(")")[0]

    rep = runner.invoke(cli.app, ["report", task_id, "-p", "demo"])
    assert rep.exit_code == 0 and "index.html" in rep.output
    assert runner.invoke(cli.app, ["report", "nope", "-p", "demo"]).exit_code == 2
    assert runner.invoke(cli.app, ["findings", "list", "-p", "demo"]).exit_code == 0
    assert runner.invoke(cli.app, ["findings", "list", "-p", "zz"]).exit_code == 2
    assert runner.invoke(cli.app, ["findings", "verify", "fd_x", "-p", "demo"]).exit_code == 2
    assert runner.invoke(cli.app, ["findings", "reject", "fd_x", "-p", "demo"]).exit_code == 2
    assert (
        runner.invoke(cli.app, ["knowledge", "note", "Use qa account", "-p", "demo"]).exit_code == 0
    )
    assert "Use qa account" in runner.invoke(cli.app, ["knowledge", "show", "-p", "demo"]).output
    assert runner.invoke(cli.app, ["knowledge", "forget", "-p", "demo"]).exit_code == 0
    for cmd in (["knowledge", "show"], ["knowledge", "note", "x"], ["knowledge", "forget"]):
        assert runner.invoke(cli.app, [*cmd, "-p", "zz"]).exit_code == 2


def test_schedule_commands(home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    _with_fake(monkeypatch, home, http, FakeLLM([]))
    out = runner.invoke(cli.app, ["schedule", "add", "check home", "-p", "demo", "--every", "30"])
    assert out.exit_code == 0, out.output
    sid = out.output.split("Scheduled ")[1].split(":")[0]
    wide = {"COLUMNS": "200"}
    assert sid in runner.invoke(cli.app, ["schedule", "list"], env=wide).output
    assert "paused" in runner.invoke(cli.app, ["schedule", "pause", sid, "-p", "demo"]).output
    assert "on" in runner.invoke(cli.app, ["schedule", "resume", sid, "-p", "demo"]).output
    assert runner.invoke(cli.app, ["schedule", "remove", sid, "-p", "demo"]).exit_code == 0
    bad = runner.invoke(cli.app, ["schedule", "add", "x", "-p", "demo", "--every", "1"])
    assert bad.exit_code == 2 and "5 minutes" in bad.output
    for cmd in (["pause", "x"], ["resume", "x"], ["remove", "x"]):
        assert runner.invoke(cli.app, ["schedule", *cmd, "-p", "demo"]).exit_code == 2
    assert runner.invoke(cli.app, ["schedule", "list", "-p", "zz"]).exit_code == 2


def test_keys_commands(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sentinel.workspace.keys import MemoryKeyStore

    store = MemoryKeyStore()
    services = build_services(home, {}, keys=store)
    monkeypatch.setattr(cli, "_services", lambda headless=True: services)
    out = runner.invoke(cli.app, ["keys", "set", "nim"], input="nvapi-secret-123\n")
    assert out.exit_code == 0 and "nvapi-secret-123" not in out.output
    assert store.values == {"nim": "nvapi-secret-123"}
    listing = runner.invoke(cli.app, ["keys", "list"]).output
    assert "keyring" in listing and "nvapi" not in listing
    assert runner.invoke(cli.app, ["keys", "set", "ollama"], input="x\n").exit_code == 2
    assert "Removed." in runner.invoke(cli.app, ["keys", "remove", "nim"]).output
    assert "No key" in runner.invoke(cli.app, ["keys", "remove", "nim"]).output


def test_qa_and_cases_commands(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    case = call(
        "save_test_case",
        title="Home page loads",
        priority="high",
        steps=["Open https://demo.test/"],
        expected="Welcome heading",
    )
    llm = FakeLLM(
        [
            "plan",
            case,
            call("finish", summary="1 case", passed=True),
            "plan",
            call("http_get", url="https://demo.test/"),
            call("case_result", status="passed", actual="Welcome shown", evidence_ids=[]),
            call("finish", summary="ok", passed=True),
            "plan",
            case,
            call("finish", summary="1 case", passed=True),
        ]
    )
    _with_fake(monkeypatch, home, http, llm)
    designed = runner.invoke(cli.app, ["qa", "design", "home page", "-p", "demo"])
    assert designed.exit_code == 0 and "TC-01" in designed.output, designed.output
    shown = runner.invoke(cli.app, ["cases", "show", "TC-01", "-p", "demo"])
    assert "1. Open https://demo.test/" in shown.output
    assert runner.invoke(cli.app, ["cases", "show", "TC-09", "-p", "demo"]).exit_code == 2
    no_cases = runner.invoke(cli.app, ["qa", "run", "-p", "demo"])
    assert no_cases.exit_code == 2 and "No approved" in no_cases.output
    assert (
        "1 case(s) approved"
        in runner.invoke(cli.app, ["cases", "approve", "all", "-p", "demo"]).output
    )
    ran = runner.invoke(cli.app, ["qa", "run", "-p", "demo", "--no-input"])
    assert ran.exit_code == 0 and "1 of 1 passed" in ran.output, ran.output
    assert "HTML:" in runner.invoke(cli.app, ["qa", "report", "-p", "demo"]).output
    edited = runner.invoke(
        cli.app, ["cases", "edit", "TC-01", "-p", "demo", "--priority", "low", "--step", "Go"]
    )
    assert edited.exit_code == 0
    assert (
        runner.invoke(
            cli.app, ["cases", "edit", "TC-01", "-p", "demo", "--priority", "urgent"]
        ).exit_code
        == 2
    )
    assert "low" in runner.invoke(cli.app, ["cases", "list", "-p", "demo"]).output
    assert "Excel:" in runner.invoke(cli.app, ["cases", "export", "-p", "demo"]).output
    assert "retired" in runner.invoke(cli.app, ["cases", "retire", "TC-01", "-p", "demo"]).output
    full = runner.invoke(cli.app, ["qa", "full", "home", "-p", "demo"], input="n\n")
    assert "Stopped after design" in full.output, full.output
    missing = runner.invoke(cli.app, ["qa", "recheck", "fd_nope", "-p", "demo"])
    assert missing.exit_code == 2


def test_chat_command(home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
    assert runner.invoke(cli.app, ["chat", "-p", "nope"]).exit_code == 2
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    llm = FakeLLM(
        [
            '{"type": "answer", "text": "**No runs** yet."}',
            '{"type": "task", "instruction": "Open https://demo.test/", "why": "asked"}',
            "plan",
            call("http_get", url="https://demo.test/"),
            call("finish", summary="Home page loads.", passed=True),
        ]
    )
    _with_fake(monkeypatch, home, http, llm)
    out = runner.invoke(
        cli.app,
        ["chat", "-p", "demo"],
        input="what failed?\n\ncheck home\ny\n/status\n/exit\n",
    )
    assert out.exit_code == 0, out.output
    assert "No runs yet" in out.output and "passed: Home page loads." in out.output
    assert "√ done" in out.output and "Bye." in out.output
    again = runner.invoke(cli.app, ["chat", "-p", "demo", "--resume"], input="")
    assert "check home" in again.output and "Bye." in again.output


def test_bare_sentinel_start_screen_setup_and_numbers(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    _with_fake(monkeypatch, home, http, FakeLLM([]))
    # provider 1, empty key (skipped), then pick option 1 (open demo), then /status
    out = runner.invoke(cli.app, [], input="1\n\n1\n/status\n9\n/exit\n")
    assert out.exit_code == 0, out.output
    assert "▀▀▀▀" in out.output and "No model key is saved" in out.output
    assert "Skipped" in out.output and "Add a key first" in out.output
    assert "-> Open demo" in out.output
    assert "Ready" in out.output and "Project" in out.output  # the start box (ADR-050)
    assert "Save a test login?" in out.output and "1) Save a test login" not in out.output
    assert "No runs yet." in out.output
    assert "(my pick)" in out.output and "Bye." in out.output


def test_setup_saves_key_and_models(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    services = build_services(home, {})
    monkeypatch.setattr(cli, "_services", lambda headless=True: services)
    monkeypatch.setattr(services.providers, "list_models", lambda _p: ["x/big-300b", "y/quick-20b"])
    out = runner.invoke(cli.app, [], input="2\ngsk-abcdefghijklmnop\n/exit\n")
    assert out.exit_code == 0, out.output
    assert "Saved in the OS keyring" in out.output
    assert "I picked these models for you" in out.output  # nobody is asked for a model
    assert services.providers.routes()["planner"] == ["groq:x/big-300b"]
    assert services.providers.routes()["chat"] == ["groq:y/quick-20b"]


def test_a_key_is_added_and_removed_in_the_chat(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = MemoryKeyStore({"nim": "nvapi-first-key-0001"})
    services = build_services(home, {}, keys=keys)
    services.providers.set_routes("actor", ["nim:a"])
    services.providers.set_routes("planner", ["nim:a"])
    monkeypatch.setattr(cli, "_services", lambda headless=True: services)
    monkeypatch.setattr(services.providers, "list_models", lambda _p: ["m1", "m2"])
    typed = [
        "add a groq key", "gsk_abcdefgh12345678",
        "/keys", "3", "",  # looked, then nothing typed
        "/keys nosuch",
        "remove the nvidia key",
        "bye",
    ]  # fmt: skip
    out = runner.invoke(cli.app, [], input="\n".join(typed) + "\n")
    assert out.exit_code == 0, out.output
    assert "groq answered: 2 models" in out.output and "Nothing changed." in out.output
    assert "Unknown provider" in out.output and "Key removed." in out.output
    assert keys.values == {"groq": "gsk_abcdefgh12345678"}
    assert "gsk_abcdefgh12345678" not in out.output


def test_settings_mode_changes_then_restarts_into_the_same_chat(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = MemoryKeyStore({"nim": "nvapi-first-key-0001"})
    starts: list[Services] = []

    def fresh(headless: bool | None = True) -> Services:
        services = build_services(home, {}, keys=keys)
        monkeypatch.setattr(services.providers, "list_models", lambda _p: ["m1", "m2"])
        starts.append(services)
        return services

    monkeypatch.setattr(cli, "_services", fresh)
    fresh().providers.set_routes("actor", ["nim:a"])
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    typed = [
        "open demo",
        "/settings",
        "test the login page",  # work is for the chat
        "4",  # browser: flip it
        "2", "3", "", "2",  # the chat's model: any name, the second one
        "my groq key is gsk_abcdefgh12345678",
        "turn on technical details",
        "done",
        "/exit",
    ]  # fmt: skip
    starts.clear()
    out = runner.invoke(cli.app, [], input="\n".join(typed) + "\n")
    assert out.exit_code == 0, out.output
    assert "Settings mode" in out.output and "That is work for the chat" in out.output
    assert "Restarting Sentinel" in out.output and out.output.count("▀▀▀▀") >= 2
    before, after = out.output.split("Restarting Sentinel")
    assert "Browser window" in before and "Browser window" not in after
    home_now = starts[-1].chat.home()
    assert home_now.show_browser and home_now.routes["chat"][0] == "nim:m2"
    assert home_now.keys == ["nim", "groq"]
    assert "you (demo) >" in after  # the same project, the same chat
    assert "Bye." in after and "gsk_abcdefgh12345678" not in out.output
    assert len(starts) == 3  # the log at start-up, the chat, the restarted chat
    assert cli.DETAILS.is_set()
    cli.DETAILS.clear()


def test_several_role_logins_are_added_in_settings_and_picked_by_name(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = MemoryKeyStore({"nim": "nvapi-first-key-0001"})
    build_services(home, {}, keys=keys).providers.set_routes("actor", ["nim:a"])
    monkeypatch.setattr(cli, "_services", lambda headless=True: build_services(home, {}, keys=keys))
    runner.invoke(
        cli.app, ["project", "create", "demo", "--url", "https://demo.test", "--env", "staging"]
    )
    typed = [
        "/settings",
        "3", "1",  # logins; no site is open, so it asks which one
        "Super Admin", "root@demo.test", "pw-root-1", "",
        "Society Manager", "asha@demo.test", "pw-asha-1", "",
        "",  # no more roles
        "done",
        "open demo",
        "login as tenant", "tim@demo.test", "pw-tim-1", "",
        "n",  # it went on by itself and asked before logging in
        "/exit",
    ]  # fmt: skip
    out = runner.invoke(cli.app, [], input="\n".join(typed) + "\n")
    assert out.exit_code == 0, out.output
    logins = LoginStore(keys)
    saved = [logins.get("demo", r) for r in ("Super Admin", "Society Manager", "Tenant")]
    users = [got.username for got in saved if got]
    assert users == ["root@demo.test", "asha@demo.test", "tim@demo.test"]
    assert "in order as Tenant" in " ".join(out.output.split())
    assert "pw-asha-1" not in out.output and "Bye." in out.output


def test_leaving_settings_with_nothing_changed_goes_straight_back(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = build_services(home, {}, keys=MemoryKeyStore({"nim": "nvapi-first-key-0001"}))
    services.providers.set_routes("actor", ["nim:a"])
    monkeypatch.setattr(cli, "_services", lambda headless=True: services)
    out = runner.invoke(cli.app, [], input="/settings\n1\n\ndone\n/exit\n")
    assert out.exit_code == 0, out.output
    assert "Nothing changed. Back to the chat." in out.output
    assert "Restarting" not in out.output and "Bye." in out.output


def test_logo_face_only_when_there_is_room() -> None:
    from rich.console import Console

    from sentinel.interfaces.cli import logo

    for art in (logo.FACE, logo.WORDMARK):  # a crooked row would bend the drawing
        assert len({len(row) for row in art.strip("\n").splitlines()}) == 1
    for width, rows in ((120, 13), (80, 5), (40, 1)):
        out = io.StringIO()
        logo.show(Console(file=out, width=width))
        lines = out.getvalue().rstrip("\n").splitlines()
        assert len(lines) == rows and max(map(len, lines)) <= width
        # only signs the usual Windows cmd fonts have
        assert set("".join(lines)) <= set(" █▀▄SENTIL")


def test_several_picks_in_one_line() -> None:
    picks = cli._picks  # type: ignore[attr-defined]
    assert picks("2 then 1", 3) == [2, 1]
    assert picks("1, 3", 3) == [1, 3]
    assert picks("2 and 1", 2) == [2, 1]
    assert picks("2", 3) == [2]
    assert picks("4", 3) == [] and picks("2 then 9", 3) == []
    assert picks("run 2", 3) == []


def test_a_slash_lists_only_the_settings() -> None:
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

    from sentinel.services.typeahead import TypeAhead

    helper = cli.LineHelper()
    helper.ahead = TypeAhead(["verify them", "make the report"], [])

    def shown(text: str) -> list[str]:
        return [c.text for c in helper.get_completions(Document(text), CompleteEvent())]

    assert shown("/") == [
        "/settings", "/login ", "/logout ", "/keys ", "/models", "/browser ", "/open ",
        "/details ", "/debug ",
    ]  # fmt: skip
    assert shown("/lo") == ["/login ", "/logout "] and shown("/qa") == []  # testing is words
    assert shown("") == ["verify them", "make the report"]  # ideas, with the down arrow
    assert shown("hello") == []
    assert cli._line_reader() is None  # type: ignore[attr-defined]  # not a terminal in tests


@pytest.mark.parametrize(
    ("keys", "sent"),
    [
        ("ver\t\r", "verify them"),  # Tab takes the grey text
        ("ver\r", "ver"),  # Enter sends only what was typed
        ("verfiy them\t\r", "verify them"),  # Tab takes the corrected line
        ("verfiy them\r", "verfiy them"),
        ("make the report\t\r", "make the report"),
    ],
)
def test_tab_takes_the_guess_and_enter_never_does(keys: str, sent: str) -> None:
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput

    from sentinel.services.typeahead import TypeAhead

    ahead = TypeAhead(["verify them", "make the report"], [])
    with create_pipe_input() as typed, create_app_session(input=typed, output=DummyOutput()):
        typed.send_text(keys)
        assert cli._read_line("you", cli.LineReader(), ahead) == sent  # type: ignore[attr-defined]


def test_suite_commands(home: Path) -> None:
    from sentinel.history.cases import CaseStatus, CaseStore, Priority
    from sentinel.workspace import ProjectStore

    runner.invoke(cli.app, ["project", "create", "shop", "--url", "https://shop.test"])
    none = runner.invoke(cli.app, ["suite", "save", "Smoke", "-p", "shop"])
    assert none.exit_code == 2 and "No approved" in none.output
    project = ProjectStore(home).open("shop")
    CaseStore(project.db).add(
        title="Home loads", area="Home", priority=Priority.HIGH, steps=["Open /"],
        expected="200", status=CaseStatus.APPROVED,
    )  # fmt: skip
    project.close()
    saved = runner.invoke(cli.app, ["suite", "save", "Smoke", "-p", "shop"])
    assert saved.exit_code == 0 and "Smoke" in saved.output and "Home loads" in saved.output
    assert "Smoke" in runner.invoke(cli.app, ["suite", "list", "-p", "shop"]).output
    assert "TC-01" in runner.invoke(cli.app, ["suite", "show", "Smoke", "-p", "shop"]).output
    assert runner.invoke(cli.app, ["suite", "show", "Nope", "-p", "shop"]).exit_code == 2
    out = runner.invoke(cli.app, ["suite", "export", "Smoke", "-p", "shop", "-f", "word"])
    assert out.exit_code == 0 and ".docx" in out.output
    bad = runner.invoke(cli.app, ["suite", "run", "Smoke", "-p", "shop", "-c", "TC-09"])
    assert bad.exit_code == 2 and "TC-09" in bad.output


def test_models_tier_and_rank(home: Path) -> None:
    assert runner.invoke(cli.app, ["models", "use", "planner", "nim:big"]).exit_code == 0
    out = runner.invoke(cli.app, ["models", "use", "backup", "nim:a", "nim:b"])
    assert "backup: nim:a -> nim:b" in out.output
    added = runner.invoke(cli.app, ["models", "use", "backup", "nim:c", "--add"])
    assert "backup: nim:a -> nim:b -> nim:c" in added.output
    assert "tier 1" in runner.invoke(cli.app, ["models", "tier", "nim:big", "1"]).output
    assert runner.invoke(cli.app, ["models", "tier", "nim:big", "12"]).exit_code == 2
    ranked = runner.invoke(cli.app, ["models", "rank"])
    assert ranked.exit_code == 0 and "nim:big" in ranked.output and "Start" in ranked.output
    shown = runner.invoke(cli.app, ["models", "show"]).output
    assert "planner tries, in order: nim:big -> nim:a -> nim:b -> nim:c" in shown


def test_models_test_command(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sentinel.llm.exam import ExamResult
    from sentinel.services.providers import ProviderService

    none = runner.invoke(cli.app, ["models", "test"])
    assert none.exit_code == 2 and "No models" in none.output

    def fake(self: ProviderService, specs: list[str] | None = None) -> list[ExamResult]:
        return [
            ExamResult(route="nim:a", score=86, seconds=1.5, answers={"write a plan": 0.5},
                       answered=7),
            ExamResult(route="nim:b", score=0, seconds=0, answers={}, error="timed out"),
        ]  # fmt: skip

    monkeypatch.setattr(ProviderService, "test_models", fake)
    out = runner.invoke(cli.app, ["models", "test"]).output
    assert "nim:a: 86/100" in out and "missed: write a plan" in out
    assert "nim:b: could not be reached" in out


def test_a_run_that_breaks_does_not_close_the_chat(
    home: Path, http: HttpAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner.invoke(cli.app, ["project", "create", "demo", "--url", "https://demo.test"])
    _with_fake(monkeypatch, home, http, FakeLLM([]))
    real = cli._services()

    def boom(*_a: object, **_k: object) -> object:
        raise RuntimeError("browser driver went away")

    monkeypatch.setattr(real.chat, "turn", boom)
    out = runner.invoke(cli.app, ["chat", "-p", "demo"], input="/status\n/exit\n")
    assert "Something went wrong inside Sentinel (RuntimeError)" in out.output
    assert "show me the logs" in out.output and "browser driver went away" not in out.output
    assert "You are still in the chat" in out.output and "Bye." in out.output


def test_esc_stops_a_run_after_the_current_step(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from sentinel.runtime.cancellation import CancellationToken

    presses = iter(["", "esc"])
    monkeypatch.setattr(cli, "_keys_during_run", lambda: next(presses, ""))
    seen = threading.Event()

    def work(cancel: CancellationToken) -> str:
        while not cancel.cancelled:
            cancel.wait(0.05)
        seen.set()
        return cancel.reason

    assert cli._background(work) == "stopped by a person (Esc)"
    assert seen.is_set()


def test_the_esc_watcher_leaves_keys_alone_while_a_question_is_asked() -> None:
    from sentinel.interfaces.cli.ports import ASKING

    ASKING.set()
    try:
        assert cli._esc_pressed() is False
    finally:
        ASKING.clear()


def test_a_line_typed_during_a_run_steers_it_and_does_not_stop_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sentinel.runtime.cancellation import CancellationToken

    keys = iter(["", "typed", "said"])
    monkeypatch.setattr(cli, "_keys_during_run", lambda: next(keys, ""))
    token = CancellationToken()
    cli.TYPED_AHEAD[:] = list("pick a society first")

    def work(cancel: CancellationToken) -> list[str]:
        while not cancel.waiting(0):
            cancel.wait(0.02)
        return cancel.hear()

    def overhear(said: str) -> str:
        token.say(said)
        return ""

    assert cli._background(work, cancel=token, overhear=overhear) == ["pick a society first"]
    assert not token.cancelled and cli.TYPED_AHEAD == []


def test_a_run_that_breaks_off_leaves_the_chat_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """The browser died on Ctrl+C and took the run with it (28 Dec)."""
    import asyncio

    def boom(_cancel: object) -> None:
        raise asyncio.CancelledError

    with pytest.raises(cli.typer.Exit):
        cli._background(boom)


def test_keys_typed_during_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    cli.TYPED_AHEAD.clear()
    for key in "wait\bt, check bills":
        cli._take_key(key)  # type: ignore[attr-defined]
    assert cli._take_key(cli.ESC) == "esc" and cli._take_key("\xe0") == ""  # type: ignore[attr-defined]
    assert cli._take_key("\r") == "said"  # type: ignore[attr-defined]
    assert "".join(cli.TYPED_AHEAD) == "wait, check bills"
    monkeypatch.setattr(cli.console, "input", lambda _prompt: " now")
    assert cli._read_line("you", None) == "wait, check bills now"  # type: ignore[attr-defined]
    assert cli.TYPED_AHEAD == []


def test_automation_commands(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    maven = FakeMaven(home)
    for key, value in maven.env.items():
        monkeypatch.setenv(key, value)
    root = sample_framework(home)
    made = ["project", "create", "shop", "--url", "https://staging.shop.test", "--env", "staging"]
    assert runner.invoke(cli.app, made).exit_code == 0

    early = runner.invoke(cli.app, ["automation", "suites", "-p", "shop"])
    assert early.exit_code == 2
    joined = runner.invoke(cli.app, ["automation", "connect", str(root), "-p", "shop"])
    assert joined.exit_code == 0 and "suites" in joined.output
    assert "smoke" in runner.invoke(cli.app, ["automation", "suites", "-p", "shop"]).output

    no = runner.invoke(cli.app, ["automation", "run", "smoke", "-p", "shop", "--no-input"])
    assert no.exit_code == 2 and maven.seen() is None
    ran = runner.invoke(cli.app, ["automation", "run", "smoke", "-p", "shop", "--allow", "execute"])
    assert ran.exit_code == 1  # two tests need a look
    assert "0 tokens" in ran.output and "TC_003" in ran.output
    again = runner.invoke(cli.app, ["automation", "results", "-p", "shop"])
    assert again.exit_code == 0 and "TC_003" in again.output
