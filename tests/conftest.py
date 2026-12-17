from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx2
import pytest

from sentinel.adapters.api.http import HttpAdapter
from sentinel.core.logs import add_secrets, stop_logging
from sentinel.llm import FakeLLM, LLMClient
from sentinel.ports import ProgressSink
from sentinel.services import ProjectService, TaskService
from sentinel.tools import Toolkit, finish_tool, http_get_tool

DEMO_URL = "https://demo.test"


def demo_handler(request: httpx2.Request) -> httpx2.Response:
    if request.url.path == "/broken":
        return httpx2.Response(500, text="Internal error")
    if request.url.path == "/api":
        return httpx2.Response(200, json={"ok": True})
    if request.url.path == "/logo.png":
        return httpx2.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
    return httpx2.Response(200, html="<html><title>Demo</title><h1>Welcome</h1></html>")


@pytest.fixture
def http() -> HttpAdapter:
    return HttpAdapter(httpx2.Client(transport=httpx2.MockTransport(demo_handler)))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("demo", url=DEMO_URL)
    return tmp_path


MakeTasks = Callable[[LLMClient], TaskService]


@pytest.fixture
def make_tasks(home: Path, http: HttpAdapter) -> MakeTasks:
    def make(llm: LLMClient) -> TaskService:
        def factory(_sink: ProgressSink) -> LLMClient:
            return llm

        return TaskService(
            home,
            llm=factory,
            tools=lambda _p: Toolkit([http_get_tool(http), finish_tool()]),
            secrets=["nvapi-supersecretvalue123"],
        )

    return make


def fake(*replies: object) -> FakeLLM:
    return FakeLLM(list(replies))  # type: ignore[arg-type]


def body(obj: object) -> bytes:
    return json.dumps(obj).encode()


@pytest.fixture(autouse=True)
def _close_log_file() -> Iterator[None]:
    """A test that starts sentinel.log in its tmp folder must not leave it open for the
    next test (ADR-025)."""
    yield
    stop_logging()
    add_secrets(())
