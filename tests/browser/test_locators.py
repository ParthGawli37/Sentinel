"""ADR-030: the locator map, and replays that heal a step when the page changed."""

from __future__ import annotations

import functools
import threading
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sentinel.adapters.browser import BrowserSession
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.services import build_services
from sentinel.workspace.locators import Strength

PAGE = """<!doctype html><title>Search</title><main>
<input aria-label="Query" name="q"> {button}
<p id="out"></p></main>
<script>document.addEventListener('click', e => {{
  if (e.target.tagName === 'BUTTON') document.getElementById('out').textContent = 'done';
}});</script>"""


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def pages(tmp_path: Path) -> Iterator[tuple[Path, str]]:
    root = tmp_path / "www"
    root.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=root))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    yield root, f"http://{host!s}:{port}"
    server.shutdown()
    server.server_close()


def _write(root: Path, button: str) -> None:
    (root / "index.html").write_text(PAGE.format(button=button), encoding="utf-8")


def test_replay_heals_a_renamed_element_and_stops_when_it_is_gone(
    tmp_path: Path, channel: str, pages: tuple[Path, str]
) -> None:
    root, url = pages
    _write(root, '<button id="go-btn">Search</button>')
    probe = BrowserSession(channel=channel)
    try:
        state = probe.goto(url + "/index.html")
    finally:
        probe.close()
    button = next(e.id for e in state.elements if e.label == "Search")

    services = build_services(tmp_path / "home", {"SENTINEL_BROWSER": channel})
    services.demo.server(port=0)
    services.projects.add_target("demo-site", name="demo", url=url, env=EnvClass.LOCAL)
    llm = FakeLLM(
        [
            "1. Search",
            call("browser_open", url=url + "/index.html"),
            call("browser_click", element=button, label="Search", why="step 1: search"),
            call("finish", summary="Searched.", passed=True),
        ]
    )
    services.tasks._llm = lambda _s: llm  # type: ignore[attr-defined]
    services.tasks._planner = None  # type: ignore[attr-defined]
    run = services.tasks.run(
        "demo-site", "Search", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    click = next(s for s in services.tasks.detail("demo-site", run.task_id).steps
                 if s.tool == "browser_click")  # fmt: skip
    assert 'Locators used: {"element":{"id":"go-btn"' in click.observation

    saved = services.guide.locators("demo-site", "/index.html")
    search = next(r for r in saved if r.name == 'button "Search"')
    assert search.strength is Strength.STRONG and search.uses == 1
    assert search.best == "id = go-btn"

    # The developers rename the id: the replay finds the button by role + label.
    _write(root, '<button id="search-submit">Search</button>')
    healed = services.tasks.replay(
        "demo-site", run.task_id, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert healed.completed, healed.summary
    assert "1 step(s) healed" in healed.summary and "id 'go-btn'" in healed.summary
    record = next(r for r in services.guide.locators("demo-site") if r.name == 'button "Search"')
    assert record.healed.startswith("Healed: id 'go-btn'")

    # The button is gone: the replay says so instead of clicking something else.
    _write(root, "")
    gone = services.tasks.replay(
        "demo-site", run.task_id, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert not gone.completed
    assert "Could not find the element again" in gone.summary

    # The guide's locator file lists the map.
    out = services.guide.build("demo-site")
    assert (out.parent / "locators.xlsx").exists()
