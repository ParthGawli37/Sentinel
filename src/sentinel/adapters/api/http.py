"""Plain HTTP requests. Reached only through the tool pipeline."""

from __future__ import annotations

import httpx2
from pydantic import BaseModel


class HttpResult(BaseModel):
    url: str
    status: int
    headers: dict[str, str]
    body: bytes
    elapsed_ms: int


class HttpAdapter:
    def __init__(self, client: httpx2.Client | None = None, timeout: float = 20.0) -> None:
        self._client = client or httpx2.Client(timeout=timeout, follow_redirects=True)

    def get(self, url: str) -> HttpResult:
        resp = self._client.get(url)
        return HttpResult(
            url=str(resp.url),
            status=resp.status_code,
            headers={k.lower(): v for k, v in resp.headers.items()},
            body=resp.content,
            elapsed_ms=int(resp.elapsed.total_seconds() * 1000),
        )
