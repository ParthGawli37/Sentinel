"""ADR-023 over a real socket: stopping a stream closes the connection, so a server that
watches its connection sees the client leave (as a provider that stops generating would)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import httpx2
import pytest

from sentinel.llm.client import AbandonedError, OpenAICompatClient, StopSignal
from sentinel.llm.types import Message


class _Slow(BaseHTTPRequestHandler):
    """Streams one chunk every 50 ms for 10 s, after ``delay`` seconds of silence; notes
    when the client hangs up."""

    delay = 0.0
    gone = threading.Event()
    sent: ClassVar[list[int]] = [0]

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        time.sleep(self.delay)
        try:
            for i in range(200):
                chunk = {
                    "id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",
                    "choices": [{"index": 0, "delta": {"content": f"{i}\n"}}],
                }  # fmt: skip
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.flush()
                _Slow.sent[0] += 1
                time.sleep(0.05)
        except ConnectionError:  # broken pipe, reset, or aborted (Windows: WinError 10053)
            _Slow.gone.set()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    _Slow.gone.clear()
    _Slow.sent[0] = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def _client(url: str) -> OpenAICompatClient:
    return OpenAICompatClient(
        provider="local", base_url=url, api_key="k", model="m",
        http_client=httpx2.Client(trust_env=False),  # type: ignore[arg-type]
    )  # fmt: skip


MSGS = [Message(role="user", content="count")]


def test_a_stop_mid_answer_closes_the_connection(server: str) -> None:
    stop = StopSignal()
    threading.Timer(0.4, stop.set).start()
    began = time.monotonic()
    with pytest.raises(AbandonedError):
        _client(server).complete_streaming(MSGS, [], lambda: None, stop)
    assert time.monotonic() - began < 1.5  # the full answer takes 10 s
    assert _Slow.gone.wait(3)  # the server saw the client hang up
    assert _Slow.sent[0] < 60


def test_a_stop_before_the_first_token_does_not_wait_for_it(server: str) -> None:
    _Slow.delay = 3.0
    try:
        stop = StopSignal()
        threading.Timer(0.3, stop.set).start()
        began = time.monotonic()
        with pytest.raises(AbandonedError):
            _client(server).complete_streaming(MSGS, [], lambda: None, stop)
        assert time.monotonic() - began < 2.0  # not the 3 s of silence plus the answer
    finally:
        _Slow.delay = 0.0
