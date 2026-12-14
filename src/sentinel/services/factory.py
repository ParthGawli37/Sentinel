"""Wires the services for a given home folder and environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from sentinel.adapters.api.http import HttpAdapter
from sentinel.core.paths import sentinel_home
from sentinel.llm.client import LLMClient
from sentinel.ports.contracts import ProgressEvent, ProgressSink
from sentinel.services.projects import ProjectService
from sentinel.services.providers import ProviderService
from sentinel.services.tasks import TaskService
from sentinel.tools.builtin import finish_tool, http_get_tool


@dataclass(frozen=True)
class Services:
    home: Path
    projects: ProjectService
    providers: ProviderService
    tasks: TaskService


def build_services(home: Path | None = None, env: Mapping[str, str] | None = None) -> Services:
    env = dict(os.environ) if env is None else env
    home = home or sentinel_home(env)
    providers = ProviderService(home, env)

    def llm(sink: ProgressSink) -> LLMClient:
        def on_fallback(src: str, dst: str) -> None:
            sink.publish(ProgressEvent(kind="provider.fallback", message=f"{src} -> {dst}"))

        return providers.router("actor", on_fallback=on_fallback)

    http = HttpAdapter()
    tasks = TaskService(
        home,
        llm=llm,
        tools=lambda: [http_get_tool(http), finish_tool()],
        secrets=providers.secrets(),
    )
    return Services(home=home, projects=ProjectService(home), providers=providers, tasks=tasks)
