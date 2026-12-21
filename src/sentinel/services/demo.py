"""DemoService: serve the bundled practice site and set up a project for it."""

from __future__ import annotations

from pathlib import Path

from sentinel.core.errors import NotFoundError
from sentinel.policy.engine import EnvClass
from sentinel.runtime.demo_server import DemoServer
from sentinel.workspace.profiles import ProjectProfile, ProjectStore, Target

DEMO_PROJECT = "demo-site"


class DemoService:
    def __init__(self, home: Path) -> None:
        self._projects = ProjectStore(home)

    def server(self, port: int = 8765) -> DemoServer:
        """Create the server and make sure the demo project points at it."""
        server = DemoServer(port=port)
        target = Target(name="demo", url=server.url, env=EnvClass.LOCAL)
        try:
            profile = self._projects.get(DEMO_PROJECT)
            profile.targets = [target]
            self._projects.update(profile)
        except NotFoundError:
            self._projects.create(
                ProjectProfile(
                    name=DEMO_PROJECT,
                    description="Bundled practice site with planted bugs.",
                    targets=[target],
                )
            )
        return server
