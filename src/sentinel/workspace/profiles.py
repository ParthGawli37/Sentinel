"""Project profiles: one per application under test, stored outside the repository."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.policy.engine import EnvClass
from sentinel.storage.db import Database

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


_GENERIC = {
    "www", "web", "app", "apps", "api", "apis", "stg", "stage", "staging", "dev", "test",
    "qa", "uat", "prod", "beta", "demo", "com", "net", "org", "in", "io", "co", "uk",
    "cloud", "server", "backend", "v1", "v2",
}  # fmt: skip


def _words(host: str) -> set[str]:
    parts = re.split(r"[.-]", host.lower())
    return {w for w in parts if len(w) >= 4 and w not in _GENERIC}


def same_app(api_host: str, site_host: str) -> bool:
    """True when an API host plainly belongs to the same app as the site, e.g.
    api.stg.example-shop.in for example-shop-staging.web.app (a shared name word)."""
    return any(
        a.startswith(b) or b.startswith(a) for a in _words(api_host) for b in _words(site_host)
    )


class Target(BaseModel):
    """Something Sentinel may act on, with its environment class."""

    name: str
    url: str
    env: EnvClass
    apk: str | None = None  # Android targets (url android://<package>): APK to install
    # The whole site (every page on this host), not only paths under ``url``. Sites
    # added in the chat are site-wide: after a login the app moves to other paths.
    site_wide: bool = False
    # False while the person has not said what kind of site or build it is: Sentinel
    # only investigates it look-only (ADR-032) and asks before anything more.
    kind_confirmed: bool = True

    def matches(self, url: str) -> bool:
        mine, theirs = urlsplit(self.url), urlsplit(url)
        if (mine.scheme, mine.netloc.lower()) != (theirs.scheme, theirs.netloc.lower()):
            return False
        return (
            self.site_wide
            or theirs.path.startswith(mine.path.rstrip("/"))
            or not mine.path.strip("/")
        )


class ProjectProfile(BaseModel):
    name: str
    description: str = ""
    targets: list[Target] = Field(default_factory=list[Target])
    allow_cloud_images: bool = False  # ADR-007
    # Roles with a saved login, in the order they were added (ADR-033). Names only: the
    # logins themselves are in the keyring.
    roles: list[str] = Field(default_factory=list[str])
    framework: str = ""  # folder of the person's own test framework (ADR-051)

    def env_for(self, url: str) -> EnvClass:
        """Environment class of a URL; anything not in a target is unclassified."""
        for t in self.targets:
            if t.matches(url):
                return t.env
        return EnvClass.UNCLASSIFIED


class Project:
    """An open project: its profile and the folders and database behind it."""

    def __init__(self, root: Path, profile: ProjectProfile) -> None:
        self.root = root
        self.profile = profile
        self.db = Database(root / "project.db")
        self.role = ""  # the role this run signs in as ("" = the site's one login)
        self.paced = False  # "guide me": the person does the steps (ADR-034)

    @property
    def evidence_dir(self) -> Path:
        return self.root / "evidence"

    @property
    def log_dir(self) -> Path:
        return self.root / "logs"

    def close(self) -> None:
        self.db.close()


class ProjectStore:
    """Creates and opens projects under ``<home>/projects/<name>``."""

    def __init__(self, home: Path) -> None:
        self._dir = home / "projects"

    def create(self, profile: ProjectProfile) -> ProjectProfile:
        if not _NAME.match(profile.name):
            raise ConfigError(
                f"'{profile.name}' is not a valid project name: use lowercase letters, "
                "digits and dashes."
            )
        root = self._dir / profile.name
        if (root / "profile.json").exists():
            raise ConfigError(f"Project '{profile.name}' already exists.")
        root.mkdir(parents=True, exist_ok=True)
        self._save(root, profile)
        return profile

    def update(self, profile: ProjectProfile) -> None:
        root = self._root(profile.name)
        self._save(root, profile)

    def get(self, name: str) -> ProjectProfile:
        root = self._root(name)
        return ProjectProfile.model_validate_json((root / "profile.json").read_text("utf-8"))

    def open(self, name: str) -> Project:
        return Project(self._root(name), self.get(name))

    def list(self) -> list[ProjectProfile]:
        if not self._dir.exists():
            return []
        return [
            ProjectProfile.model_validate_json((p / "profile.json").read_text("utf-8"))
            for p in sorted(self._dir.iterdir())
            if (p / "profile.json").exists()
        ]

    def _root(self, name: str) -> Path:
        root = self._dir / name
        if not _NAME.match(name) or not (root / "profile.json").exists():
            raise NotFoundError(f"No project '{name}'. Create it with: sentinel project create")
        return root

    @staticmethod
    def _save(root: Path, profile: ProjectProfile) -> None:
        (root / "profile.json").write_text(profile.model_dump_json(indent=2), encoding="utf-8")
