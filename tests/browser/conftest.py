from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from sentinel.adapters.browser import BrowserSession, default_channel
from sentinel.runtime.demo_server import DemoServer


def _channel() -> str:
    return os.environ.get("SENTINEL_BROWSER") or default_channel()


@pytest.fixture(scope="session")
def channel() -> str:
    session = BrowserSession(channel=_channel())
    try:
        session.read()
    except Exception as exc:
        pytest.skip(f"no browser available ({exc.__class__.__name__}); run playwright install")
    finally:
        session.close()
    return _channel()


@pytest.fixture
def site() -> Iterator[str]:
    server = DemoServer(port=0)
    url = server.start()
    yield url
    server.stop()


@pytest.fixture
def session(channel: str) -> Iterator[BrowserSession]:
    s = BrowserSession(channel=channel)
    yield s
    s.close()
