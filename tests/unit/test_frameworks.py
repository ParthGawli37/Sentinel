"""Reading a Java/TestNG framework folder and its results (ADR-051)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from sentinel.adapters.frameworks.maven_testng import (
    Framework,
    FrameworkSuite,
    MavenRunner,
    detect,
    find_maven,
)
from sentinel.adapters.frameworks.results import masker, read_testng
from sentinel.core.errors import ConfigError
from sentinel.core.redact import Redactor
from sentinel.history.automation import TestStatus
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.automation import match_account
from tests.fake_maven import RESULTS, FakeMaven, sample_framework


def test_a_framework_is_read_without_changing_it(tmp_path: Path) -> None:
    root = sample_framework(tmp_path)
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}
    fw = detect(f'"{root}"')  # a path dragged in comes with quotes
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*")} == before
    assert [s.name for s in fw.suites] == ["mobile-smoke", "regression", "selftest", "smoke"]
    assert [s.name for s in fw.suites if s.mobile] == ["mobile-smoke"]
    assert fw.suite("Shop Smoke").name == fw.suite("SMOKE").name == "smoke"
    assert fw.tests == 6 and fw.case_ids["ShopTests.cartTotal"] == "TC_003"
    assert fw.environment == "staging" and fw.environment_for("selftest") == "selftest"
    assert fw.sites["staging"]["base.url"] == "https://staging.shop.test"
    assert fw.sites["selftest"] == {}
    accounts = {a.title: (a.user_var, a.password_var) for a in fw.accounts}
    assert accounts == {
        "Super Admin": ("ADMIN_LOGIN", "ADMIN_PASSWORD"),
        "Shop Manager": ("MANAGER_LOGIN", "MANAGER_PASSWORD"),
    }
    with pytest.raises(ConfigError, match="has no suite nightly"):
        fw.suite("nightly")


def test_folders_it_cannot_run_are_explained(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="There is no folder"):
        detect(tmp_path / "nope")
    with pytest.raises(ConfigError, match=r"no pom\.xml"):
        detect(tmp_path)
    (tmp_path / "pom.xml").write_text("<project><artifactId>junit</artifactId></project>")
    with pytest.raises(ConfigError, match="does not use TestNG"):
        detect(tmp_path)
    (tmp_path / "pom.xml").write_text("<project><artifactId>testng</artifactId></project>")
    with pytest.raises(ConfigError, match="no TestNG suite files"):
        detect(tmp_path)


def test_a_fixed_suite_file_is_passed_as_a_file(tmp_path: Path) -> None:
    (tmp_path / "pom.xml").write_text(
        "<project>testng<suiteXmlFile>${basedir}/testng.xml</suiteXmlFile></project>"
    )
    (tmp_path / "testng.xml").write_text('<suite name="All"/>')
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.properties").write_text("site=https\\://shop.test\n#x=https://no.test")
    fw = detect(tmp_path)
    assert fw.sites == {"": {"site": "https://shop.test"}}
    command = MavenRunner(FakeMaven(tmp_path / "m").env).command(fw, "all", "")
    assert command[1:] == [
        "-B", "test", "-Dsurefire.suiteXmlFiles=testng.xml", "-Dsite=https://shop.test",
    ]  # fmt: skip


def test_every_kind_of_result_is_told_apart() -> None:
    got = {r.name: r for r in read_testng(RESULTS, {"ShopTests.cartTotal": "TC_003"})}
    assert len(got) == 6  # set-up methods and first tries are not tests of their own
    cart = got["ShopTests.cartTotal"]
    assert (cart.status, cart.case_id, cart.attempts) == (TestStatus.FAILED, "TC_003", 2)
    assert cart.reason == "Cart total expected [100] but found [90]"
    assert cart.where.startswith("ShopTests.java:")
    assert got["ShopTests.ordersOpen"].status is TestStatus.BROKEN
    assert got["ShopTests.searchAnswers"].status is TestStatus.FLAKY
    assert got["ShopTests.siteIsSet"].status is TestStatus.PASSED
    row = got["ShopTests.signInRows[TC_006]"]
    assert row.case_id == "TC_006" and "pw&12345" not in row.model_dump_json()


def test_a_password_is_hidden_as_xml_writes_it_too() -> None:
    mask = masker(["pw&12345"], Redactor(["pw&12345"]))
    assert "12345" not in mask(RESULTS)
    assert "12345" not in mask("message='pw&amp;12345'")


@pytest.mark.parametrize(
    ("roles", "expected"),
    [
        (["Shop Manager", "Admin"], "Shop Manager"),
        (["Society Manager", "Tenant"], "Society Manager"),
        (["Society Manager", "Facility Manager"], ""),  # which one? never guessed
        (["Tenant"], ""),
    ],
)
def test_a_login_goes_to_an_account_only_when_it_is_clear(
    tmp_path: Path, roles: list[str], expected: str
) -> None:
    manager = next(a for a in detect(sample_framework(tmp_path)).accounts if a.prefix == "MANAGER")
    assert match_account(manager, roles) == expected


def test_the_run_gets_the_logins_and_its_output_is_kept(tmp_path: Path) -> None:
    maven, fw = FakeMaven(tmp_path), detect(sample_framework(tmp_path))
    runner = MavenRunner({**maven.env, "OPENAI_API_KEY": "sk-x", "ADMIN_LOGIN": "old"}, poll=0.05)
    said: list[str] = []
    got = runner.run(
        fw, "smoke", "staging", extra_env={"MANAGER_PASSWORD": "pw-12345"},
        drop=["OPENAI_API_KEY", "ADMIN_LOGIN"], cancel=CancellationToken(), progress=said.append,
    )  # fmt: skip
    assert got.exit_code == 1 and got.results_xml == RESULTS and "T E S T S" in got.log
    seen = maven.seen()
    assert seen is not None
    env, args = seen["env"], seen["args"]
    assert isinstance(env, dict) and isinstance(args, list)
    assert env["MANAGER_PASSWORD"] == "pw-12345"  # noqa: S105
    assert "OPENAI_API_KEY" not in env and "ADMIN_LOGIN" not in env
    assert "-Dsuite=smoke" in args and "-Dbase.url=https://staging.shop.test" in args
    assert not any("pw-12345" in str(a) for a in args)  # never on the command line
    assert said[0] == "Building the framework"


def test_old_results_are_never_taken_for_new_ones(tmp_path: Path) -> None:
    maven, root = FakeMaven(tmp_path), sample_framework(tmp_path)
    old = root / "target" / "surefire-reports" / "testng-results.xml"
    old.parent.mkdir(parents=True)
    old.write_text(RESULTS, "utf-8")
    os.utime(old, (1, 1))
    maven.set("compile")
    got = MavenRunner(maven.env, poll=0.05).run(
        detect(root), "smoke", "staging", extra_env={}, drop=[], cancel=CancellationToken(),
        progress=lambda _m: None,
    )  # fmt: skip
    assert got.results_xml == ""


@pytest.mark.parametrize("why", ["person", "time"])
def test_a_run_can_be_stopped(tmp_path: Path, why: str) -> None:
    maven, fw = FakeMaven(tmp_path), detect(sample_framework(tmp_path))
    maven.set("hang")
    cancel = CancellationToken()
    if why == "person":
        cancel.cancel("Esc")
    got = MavenRunner(maven.env, poll=0.05).run(
        fw, "smoke", "staging", extra_env={}, drop=[], cancel=cancel,
        progress=lambda _m: None, timeout=1.0,
    )  # fmt: skip
    assert got.exit_code is None and got.seconds < 30
    assert got.stopped == ("Esc" if why == "person" else "no end after 0 minutes")


def test_only_plain_names_reach_the_command_line(tmp_path: Path) -> None:
    fw = Framework(
        root=str(tmp_path), suites=[FrameworkSuite(name="a")], suite_property="suite",
        suite_pattern="{}.xml", sites={"x": {"url": "https://a.test/?a=1&calc"}},
    )  # fmt: skip
    runner = MavenRunner(FakeMaven(tmp_path).env)
    assert not any("calc" in part for part in runner.command(fw, "a", "x"))
    with pytest.raises(ConfigError):
        runner.command(fw, "a & calc", "x")
    with pytest.raises(ConfigError):
        runner.command(fw, "a", "x & calc")


def test_maven_is_found_or_asked_for(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot find Maven"):
        find_maven(tmp_path, {"PATH": str(tmp_path)})
    fake = FakeMaven(tmp_path / "programs")
    home = tmp_path / "home"
    shutil.copytree(fake.bin, home / "bin")
    assert Path(find_maven(tmp_path, {"PATH": "", "MAVEN_HOME": str(home)})).parent == home / "bin"


@pytest.mark.skipif(
    not os.environ.get("SENTINEL_REAL_MAVEN"), reason="set SENTINEL_REAL_MAVEN=1 (downloads)"
)
def test_a_real_maven_run(tmp_path: Path) -> None:
    fw = detect(sample_framework(tmp_path))
    subprocess.run([find_maven(tmp_path, os.environ), "-v"], check=True)  # noqa: S603
    got = MavenRunner().run(
        fw, "regression", "staging", extra_env={"MANAGER_PASSWORD": "pw&12345"}, drop=[],
        cancel=CancellationToken(), progress=lambda _m: None,
    )  # fmt: skip
    statuses = sorted(r.status.value for r in read_testng(got.results_xml))
    assert statuses == ["broken", "failed", "flaky", "passed", "passed", "passed"]
