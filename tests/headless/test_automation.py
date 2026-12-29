"""Headless counterparts of `sentinel automation ...` and "run my automation tests" (ADR-051)."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.ports import ApprovalDecision, ApprovalRequest, RecordingProgressSink
from sentinel.services import Services, build_services
from sentinel.services.chat import ChatReply
from sentinel.services.words import plain_command
from sentinel.workspace import ProjectStore
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import EnvClass, ProjectProfile, Target
from tests.fake_maven import RESULTS, FakeMaven, sample_framework

PASSWORD = "pw&12345"  # noqa: S105 - the one in the recorded results
SITE = "https://staging.shop.test"


class _Asked:
    def __init__(self, answer: ApprovalDecision = ApprovalDecision.ALLOW) -> None:
        self.answer = answer
        self.requests: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.requests.append(request)
        return self.answer


class _World:
    def __init__(self, tmp: Path, env: EnvClass = EnvClass.STAGING, site: str = SITE) -> None:
        self.home = tmp / "home"
        self.maven = FakeMaven(tmp)
        self.root = sample_framework(tmp)
        ProjectStore(self.home).create(
            ProjectProfile(name="shop", targets=[Target(name="web", url=site, env=env)])
        )
        self.services: Services = build_services(self.home, self.maven.env, keys=MemoryKeyStore())
        self.asked = _Asked()
        self.sink = RecordingProgressSink()

    def login(self, role: str, user: str = "m@shop.test", password: str = PASSWORD) -> None:
        self.services.chat.save_login("shop", user, password, role)

    def connect(self) -> _World:
        self.services.automation.connect("shop", str(self.root))
        return self

    def say(self, text: str) -> ChatReply:
        chat = self.services.chat
        return chat.turn(chat.start("shop"), text, approvals=self.asked, sink=self.sink)

    def env(self) -> dict[str, str]:
        seen = self.maven.seen()
        assert seen is not None
        env = seen["env"]
        assert isinstance(env, dict)
        return env


def test_connect_run_and_read_in_plain_words(tmp_path: Path) -> None:
    w = _World(tmp_path)
    w.login("Shop Manager")
    reply = w.say(f"connect my selenium framework at {w.root}")
    assert "6 test methods" in reply.text and "no tokens" in reply.text
    assert reply.options[0].command == "/automation run smoke"
    assert "no AI model" in reply.options[0].about
    assert not w.asked.requests and w.maven.seen() is None  # looking needs no yes

    reply = w.say("run my automation smoke tests as shop manager")
    assert "smoke: 6 tests, 4 passed, 1 failed a check, 1 could not finish. 0 tokens" in reply.text
    assert "TC_003: The cart total is right. Check failed: Cart total expected [100]" in reply.text
    assert "not bugs yet" in reply.text and reply.ran
    [asked] = w.asked.requests  # one yes for the whole run
    assert asked.permission == "execute" and "automation suite smoke" in asked.plain
    assert SITE in asked.where
    assert w.env()["MANAGER_LOGIN"] == "m@shop.test" and w.env()["MANAGER_PASSWORD"] == PASSWORD

    assert reply.report is not None
    page = Path(reply.report).read_text("utf-8")
    assert "0 tokens" in page and "TC_003" in page and "own.html" in page
    again = w.say("how did my automation tests go?")
    assert "4 passed" in again.text and not again.ran and len(w.asked.requests) == 1


def test_the_password_is_in_no_file_sentinel_keeps(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.login("Shop Manager")
    w.say("run my automation smoke tests")
    kept = [p for p in w.home.rglob("*") if p.is_file()]
    assert any(p.suffix == ".html" for p in kept) and any("evidence" in p.parts for p in kept)
    for file in kept:
        data = file.read_bytes()
        assert PASSWORD.encode() not in data and b"pw&amp;12345" not in data, file


def test_a_named_role_is_the_only_login_given(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.login("Shop Manager")
    w.login("Super Admin", "a@shop.test", "admin-pw-1")
    w.say("run my automation smoke tests")
    assert w.env()["ADMIN_LOGIN"] == "a@shop.test" and w.env()["MANAGER_LOGIN"] == "m@shop.test"
    w.say("run my automation smoke tests as super admin")
    assert w.env()["ADMIN_LOGIN"] == "a@shop.test" and "MANAGER_LOGIN" not in w.env()
    reply = w.say("run my automation smoke tests as tenant")
    assert "tenant" in reply.text.lower() and len(w.asked.requests) == 2  # asks for a login


def test_a_missing_login_is_said(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.login("Shop Manager")
    assert "No saved login for: Super Admin." in w.say("run my selenium smoke suite").text


def test_no_means_nothing_runs(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.asked = _Asked(ApprovalDecision.DENY)
    assert w.say("run my automation smoke tests").text == "OK, not running it."
    assert w.maven.seen() is None
    with pytest.raises(NotFoundError):
        w.services.automation.latest("shop")


@pytest.mark.parametrize(
    ("env", "site", "why"),
    [
        (EnvClass.PRODUCTION, SITE, "a live site"),
        (EnvClass.STAGING, "https://other.test", "not the site of this project"),
    ],
)
def test_live_and_foreign_sites_are_refused(
    tmp_path: Path, env: EnvClass, site: str, why: str
) -> None:
    w = _World(tmp_path, env, site).connect()
    assert why in w.say("run my automation smoke tests").text
    assert not w.asked.requests and w.maven.seen() is None


def test_local_suites_need_no_login_or_yes_and_android_waits(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.login("Shop Manager")
    assert "selftest: 6 tests" in w.say("run the framework selftest").text
    assert not w.asked.requests and "MANAGER_LOGIN" not in w.env()
    assert "Android" in w.say("run my automation mobile smoke").text


def test_the_next_run_says_what_changed(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.say("run my automation smoke tests")
    fixed = RESULTS.replace("java.lang.IllegalStateException", "java.lang.AssertionError")
    head, _, tail = fixed.rpartition('name="siteIsSet"')
    w.maven.set(results=head + 'name="siteIsSet"' + tail.replace('"PASS"', '"FAIL"', 1))
    assert "Since the run before: 1 new, 0 fixed" in w.say("run my automation smoke tests").text
    w.maven.set()
    assert "0 new, 1 fixed" in w.say("run my automation smoke tests").text


def test_a_framework_that_does_not_compile_says_so(tmp_path: Path) -> None:
    w = _World(tmp_path).connect()
    w.maven.set("compile")
    reply = w.say("run my automation smoke tests")
    assert reply.kind == "error" and "does not compile" in reply.text
    assert "LoginTests.java:[12,5]" in reply.text


def test_not_connected_and_wrong_names(tmp_path: Path) -> None:
    w = _World(tmp_path)
    assert "connect my framework at" in w.say("run my automation tests").text
    w.connect()
    assert "these suites" in w.say("run my automation tests").text  # which one?
    assert "has no suite nightly" in w.say("run my automation nightly tests").text
    with pytest.raises(ConfigError):
        w.services.automation.connect("shop", str(tmp_path))
    ahead = w.services.chat.type_ahead(w.services.chat.start("shop"))
    assert ahead.rest("run my automation sm") == "oke tests"
    can, _ = w.services.chat.surroundings(w.services.chat.start("shop"))
    assert any("automation framework" in line for line in can)


@pytest.mark.parametrize(
    ("said", "command"),
    [
        ("connect my framework at C:\\FORGE\\my tests", "/automation connect C:\\FORGE\\my tests"),
        ('use my selenium framework "D:\\qa tests"', '/automation connect "D:\\qa tests"'),
        ("my automation framework is at C:\\qa", "/automation connect C:\\qa"),
        ("run my automation smoke tests", "/automation run smoke"),
        ("run the selenium cross browser suite", "/automation run cross-browser"),
        ("run my automation regression as the Society Manager",
         "/automation run regression as Society Manager"),
        ("run the regression suite from my framework", "/automation run regression"),
        ("run my automation tests", "/automation"),
        ("what suites does my framework have?", "/automation"),
        ("show the automation results", "/automation results"),
        # Sentinel's own jobs and ordinary talk stay what they were
        ("run the smoke suite", ""),
        ("what is a framework?", ""),
        ("run the automation page and then log out", ""),
        ("open the automation page", ""),
        ("run TC-02", "/runcases TC-02"),
    ],
)  # fmt: skip
def test_plain_words(said: str, command: str) -> None:
    assert plain_command(said) == command
