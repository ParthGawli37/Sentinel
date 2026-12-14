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


def test_settings_round_trip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "home")
    assert store.load() == Settings()
    store.save(Settings(roles={"actor": ["nim:m"]}))
    assert store.load().roles == {"actor": ["nim:m"]}
