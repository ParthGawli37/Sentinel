"""ProjectService: create, list and inspect project profiles."""

from __future__ import annotations

from pathlib import Path

from sentinel.core.errors import ConfigError
from sentinel.policy.engine import EnvClass
from sentinel.workspace.profiles import ProjectProfile, ProjectStore, Target


class ProjectService:
    def __init__(self, home: Path) -> None:
        self._store = ProjectStore(home)

    def create(
        self,
        name: str,
        *,
        url: str | None = None,
        env: EnvClass = EnvClass.STAGING,
        description: str = "",
    ) -> ProjectProfile:
        targets = [Target(name="default", url=url, env=env)] if url else []
        return self._store.create(
            ProjectProfile(name=name, description=description, targets=targets)
        )

    def add_target(
        self, project: str, *, name: str, url: str, env: EnvClass, apk: str | None = None
    ) -> ProjectProfile:
        """Add or replace a target. Android apps use ``android://<package>`` plus an APK."""
        if apk is not None:
            path = Path(apk).expanduser().resolve()
            if not path.is_file():
                raise ConfigError(f"APK not found: {path}")
            apk = str(path)
        profile = self._store.get(project)
        profile.targets = [t for t in profile.targets if t.name != name]
        profile.targets.append(Target(name=name, url=url, env=env, apk=apk))
        self._store.update(profile)
        return profile

    def get(self, name: str) -> ProjectProfile:
        return self._store.get(name)

    def list(self) -> list[ProjectProfile]:
        return self._store.list()
