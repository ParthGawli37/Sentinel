from __future__ import annotations

import functools
import os
import threading
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
