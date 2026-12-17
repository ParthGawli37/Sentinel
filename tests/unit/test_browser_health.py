"""Page health (ADR-022): which failed requests mean the app is broken."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from sentinel.adapters.browser.playwright_adapter import PageState, breaks_page, is_noise
from sentinel.runtime.cancellation import CancellationToken
from sentinel.storage.db import Database
from sentinel.tools.browser import OpenArgs, browser_tools
from sentinel.tools.common import ScreenTracker
from sentinel.tools.contract import ToolContext
from sentinel.workspace.knowledge import KnowledgeStore


def test_analytics_ads_and_monitoring_hosts_are_noise() -> None:
    assert is_noise("https://www.google-analytics.com/g/collect?v=2")
    assert is_noise("https://googletagmanager.com/gtm.js")
    assert is_noise("https://o1.ingest.sentry.io/api/1/envelope/")
    assert not is_noise("https://shop.test/api/orders")
    assert not is_noise("https://notsentry.io.shop.test/api")


@pytest.mark.parametrize(
    ("url", "kind", "status", "failure", "broken"),
    [
        ("https://shop.test/api/orders", "fetch", 500, "", True),
        ("https://shop.test/api/orders", "xhr", 503, "", True),
        ("https://shop.test/app.js", "script", 502, "", True),
        ("https://shop.test/api/orders", "fetch", None, "net::ERR_CONNECTION_REFUSED", True),
        ("https://api.shop.test/x", "xhr", None, "net::ERR_FAILED", True),  # e.g. CORS
        # a negative test expects these: shown, not a failed step
        ("https://shop.test/api/login", "fetch", 401, "", False),
        ("https://shop.test/api/form", "xhr", 422, "", False),
        # not vital to the page
        ("https://shop.test/logo.png", "image", 500, "", False),
        ("https://shop.test/font.woff2", "font", None, "net::ERR_FAILED", False),
        # abandoned by the browser, or noise
        ("https://shop.test/api/orders", "fetch", None, "net::ERR_ABORTED", False),
        ("https://www.google-analytics.com/g/collect", "fetch", 500, "", False),
        ("https://shop.test/favicon.ico", "document", 500, "", False),
    ],
)
def test_breaks_page(url: str, kind: str, status: int | None, failure: str, broken: bool) -> None:
    assert breaks_page(url, kind, status, failure) is broken


class _Session:
    def __init__(self, state: PageState) -> None:
        self.state = state
        self.current_url = state.url
        self.reopened = False

    def goto(self, url: str) -> PageState:
        return self.state

    def screenshot(self) -> bytes:
        return b"png"


def _open(tmp_path: Path, state: PageState) -> tuple[bool, str]:
    db = Database(tmp_path / "p.db")
    specs = browser_tools(cast(Any, _Session(state)), KnowledgeStore(db), ScreenTracker())
    spec = next(s for s in specs if s.name == "browser_open")
    ctx = ToolContext(task_id="t", cancel=CancellationToken())
    out = spec.handler(OpenArgs.model_validate({"url": state.url}), ctx)
    return out.ok, out.observation


def test_a_broken_api_call_fails_the_step(tmp_path: Path) -> None:
    state = PageState(
        url="https://shop.test/orders",
        title="Orders",
        status=200,
        failed_requests=["500 https://shop.test/api/orders"],
        broken_requests=["500 https://shop.test/api/orders"],
    )
    ok, text = _open(tmp_path, state)
    assert not ok and "500 https://shop.test/api/orders" in text


def test_an_expected_4xx_is_shown_but_the_step_is_ok(tmp_path: Path) -> None:
    state = PageState(
        url="https://shop.test/login",
        title="Login",
        status=200,
        failed_requests=["401 https://shop.test/api/login"],
    )
    ok, text = _open(tmp_path, state)
    assert ok and "401 https://shop.test/api/login" in text
