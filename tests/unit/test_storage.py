from pathlib import Path

import pytest

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.evidence import EvidenceStore
from sentinel.history import HistoryStore, TaskStatus
from sentinel.policy import EnvClass
from sentinel.storage.db import Database
from sentinel.workspace import ProjectProfile, ProjectStore, Settings, SettingsStore, Target


def test_evidence_is_content_addressed_and_verified(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path / "ev", Database(tmp_path / "p.db"))
    a = store.put(task_id="t", kind="log", media_type="text/plain", data=b"hi", tool="x")
    b = store.put(task_id="t", kind="log", media_type="text/plain", data=b"hi", tool="x")
    assert a.sha256 == b.sha256 and a.id != b.id
    path = store.blob_path(a.sha256)
    assert path.parent.name == a.sha256[:2]
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="hash check"):
        store.read(a)


def test_history_lifecycle_and_recovery(tmp_path: Path) -> None:
    h = HistoryStore(Database(tmp_path / "p.db"), tmp_path / "logs")
    h.create_task("t1", "do it")
    h.update("t1", status=TaskStatus.EXECUTING)
    h.create_task("t2", "done one")
    h.update("t2", status=TaskStatus.DONE, summary="ok")
    assert h.mark_interrupted() == ["t1"]
    assert h.get("t1").status is TaskStatus.INTERRUPTED
    assert {t.id for t in h.list()} == {"t1", "t2"}
    kinds = [e["kind"] for e in h.read_log("t1")]
    assert kinds == ["task.created", "task.status", "task.status"]
    with pytest.raises(NotFoundError):
        h.get("missing")
    with pytest.raises(NotFoundError):
        h.read_log("missing")


def test_project_store(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path)
    assert store.list() == []
    profile = ProjectProfile(
        name="shop",
        targets=[Target(name="staging", url="https://staging.shop.test/app", env=EnvClass.STAGING)],
    )
    store.create(profile)
    with pytest.raises(ConfigError, match="already exists"):
        store.create(profile)
    with pytest.raises(ConfigError, match="not a valid"):
        store.create(ProjectProfile(name="Bad Name"))
    with pytest.raises(NotFoundError):
        store.get("nope")
    got = store.get("shop")
    assert got.env_for("https://staging.shop.test/app/login") is EnvClass.STAGING
    assert got.env_for("https://staging.shop.test/other") is EnvClass.UNCLASSIFIED
    assert got.env_for("http://staging.shop.test/app") is EnvClass.UNCLASSIFIED
    assert [p.name for p in store.list()] == ["shop"]
    project = store.open("shop")
    assert project.evidence_dir.name == "evidence"
    project.close()


def test_root_target_matches_every_path() -> None:
    t = Target(name="x", url="https://a.test", env=EnvClass.LOCAL)
    assert t.matches("https://A.test/deep/path")


def test_site_wide_target_covers_pages_after_login() -> None:
    login = "https://a.test/web/index.php/auth/login"
    narrow = Target(name="x", url=login, env=EnvClass.STAGING)
    wide = Target(name="x", url=login, env=EnvClass.STAGING, site_wide=True)
    after = "https://a.test/web/index.php/dashboard/index"
    assert not narrow.matches(after) and wide.matches(after)
    assert not wide.matches("https://other.test/web/index.php/dashboard/index")


def test_plan_cleanup() -> None:
    from sentinel.orchestrator.agent import NO_PLAN, clean_plan

    tools = ["remember", "browser_open"]
    assert clean_plan("Plan:\n1. Open it\n2. Check it", tools) == "1. Open it\n2. Check it"
    assert clean_plan("remember\nKey facts:\n- url: x\nEvidence: none", tools) == NO_PLAN
    as_json = (
        '{"tool": "browser_open", "args": {"url": "https://a.test/login"}}\n'
        '{"tool": "browser_read", "args": {}}\n'
        '{"name": "browser_login", "arguments": {"username_element": "e1"}}\n'
        '{"tool": "save_workflow", "args": {}}\n'
        '{"tool": "custom_tool"}'
    )
    assert clean_plan(as_json, tools) == (
        "1. Open https://a.test/login\n2. Read the page\n3. Log in with the saved test account"
        "\n4. Save workflow\n5. Custom tool"
    )
    assert clean_plan("**remember**:\n- a\n", tools) == NO_PLAN
    assert clean_plan("", tools) == NO_PLAN
    assert clean_plan("Just open the page.", tools) == "Just open the page."


def test_settings_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "home")
    assert store.load() == Settings()
    store.save(Settings(roles={"actor": ["nim:m"]}))
    assert store.load().roles == {"actor": ["nim:m"]}


def test_navigation_map_keeps_the_app_order_and_its_ticks(tmp_path: Path) -> None:
    from sentinel.tools.common import NavigationArgs
    from sentinel.workspace.knowledge import KnowledgeStore, NavItem, NavStatus, Workflow

    store = KnowledgeStore(Database(tmp_path / "p.db"))
    lines = "1. Dashboard\n2. Admin > Users | /admin/users\n- Leave\n- Admin > Jobs\n- Sign out"
    args = NavigationArgs.model_validate({"items": lines})
    store.save_navigation([NavItem(**e.model_dump()) for e in args.items])
    # Admin was never listed on its own: it is added, with its sub-menus right after it.
    assert [i.path for i in store.navigation()] == [
        "Dashboard", "Admin", "Admin > Users", "Admin > Jobs", "Leave", "Sign out",
    ]  # fmt: skip
    assert store.navigation()[2].url == "/admin/users"
    assert store.navigation()[-1].status == NavStatus.SKIPPED
    assert store.progress() == (1, 6)
    item = store.next_item()
    assert item is not None and item.label == "Dashboard"
    store.save_workflow(Workflow(module="Leave"))
    store.save_workflow(Workflow(module="Admin > Users"))
    assert store.tick("users") is not None and store.tick("nowhere") is None
    assert [f.module for f in store.workflows()] == ["Admin > Users", "Leave"]
    found = store.next_item(["admin"])
    assert found is not None and found.label == "Admin"
    store.save_navigation([*store.navigation(), NavItem(label="Reports")])  # read again
    assert store.navigation()[2].status == NavStatus.DONE and store.progress() == (2, 7)
    assert "[x] 3. Users" in store.prompt_context()
    store.restart_navigation()
    assert store.progress() == (1, 7)
    store.forget()
    assert store.navigation() == []
