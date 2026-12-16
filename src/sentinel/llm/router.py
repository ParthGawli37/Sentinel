"""Role-based fallback across provider/model routes (blueprint section 4.4, ADR-021).

Switching is meant to go unnoticed:

- Hedging: the first route is asked; if it has not started answering within
  ``hedge_after`` seconds (or fails), the next route is asked too, and the first good
  answer wins. A streamed route counts as alive from its first token, so a big model
  that is slow but answering is not cut off.
- Circuit breaker: a route that failed or was too slow to start is skipped at once for
  a while (``RouteHealth``, shared by every router of the process), so later steps go
  straight to a working model.
- Health probe: while a route is skipped, a tiny request checks it now and then in the
  background; as soon as it answers, it is first again.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any, cast

from sentinel.core.errors import ProviderError
from sentinel.llm.client import LLMClient
from sentinel.llm.exam import usable
from sentinel.llm.stats import ModelStats
from sentinel.llm.types import Completion, Message, ToolSchema

FallbackHook = Callable[[str, str], None]

HEDGE_AFTER = 6.0  # seconds without a first token before a backup is asked too (until
# the model's own usual speed is known)
DOWN_SECONDS = 120.0  # a failed or silent route is skipped this long (unless a probe works)
PROBE_EVERY = 20.0  # seconds between health probes of a skipped route


class RouteHealth:
    """Which routes are skipped for now; shared by all routers of one process."""

    def __init__(
        self,
        *,
        down_seconds: float = DOWN_SECONDS,
        probe_every: float | None = None,
        probe_fast: float = HEDGE_AFTER,
        stats: ModelStats | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.stats = stats or ModelStats()
        self._down: dict[str, float] = {}
        self._lock = threading.Lock()
        self._probing: set[str] = set()
        self._down_seconds = down_seconds
        self._probe_every = probe_every
        self._probe_fast = probe_fast  # a probe must be answered this fast to count
        self._clock = clock

    def is_down(self, label: str) -> bool:
        with self._lock:
            return self._down.get(label, 0.0) > self._clock()

    def mark_down(self, label: str, client: LLMClient | None = None) -> None:
        self.stats.fail(label)
        with self._lock:
            self._down[label] = self._clock() + self._down_seconds
            start = (
                client is not None and self._probe_every is not None and label not in self._probing
            )
            if start:
                self._probing.add(label)
        if start and client is not None:
            threading.Thread(target=self._probe, args=(label, client), daemon=True).start()

    def mark_up(self, label: str) -> None:
        with self._lock:
            self._down.pop(label, None)

    def _probe(self, label: str, client: LLMClient) -> None:
        ping = [Message(role="user", content="Reply with the word ok.")]
        try:
            while self.is_down(label) and self._probe_every is not None:
                time.sleep(self._probe_every)
                began = time.monotonic()
                try:
                    client.complete(ping, [])
                except ProviderError:
                    continue
                if time.monotonic() - began <= self._probe_fast:
                    self.mark_up(label)
        finally:
            with self._lock:
                self._probing.discard(label)


class Router:
    """Tries the routes in order with hedging; ``answered`` is the route that gave the
    last answer."""

    def __init__(
        self,
        chain: list[tuple[str, LLMClient]],
        on_fallback: FallbackHook | None = None,
        *,
        on_backup: FallbackHook | None = None,
        health: RouteHealth | None = None,
        hedge_after: float = HEDGE_AFTER,
        tier: Callable[[str], int | None] | None = None,
    ) -> None:
        if not chain:
            raise ValueError("a router needs at least one route")
        self._chain = chain
        self._on_fallback = on_fallback
        self._on_backup = on_backup  # (primary, the backup that answered)
        self._health = health or RouteHealth()
        self._hedge_after = hedge_after
        self._tier: Callable[[str], int | None] = tier or _no_tier
        self.answered = ""

    @property
    def labels(self) -> list[str]:
        return [label for label, _ in self._chain]

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        up = [r for r in self._chain if not self._health.is_down(r[0])]
        order = up + [r for r in self._chain if r not in up]
        errors: list[str] = []
        pool = ThreadPoolExecutor(max_workers=len(order))
        running: dict[Future[Completion], tuple[str, LLMClient, threading.Event]] = {}
        nxt = 0
        held: tuple[str, Completion] | None = None  # a weaker model's answer, kept in reserve

        def better(a: str, b: str) -> bool:
            ta, tb = self._tier(a), self._tier(b)
            return ta is not None and tb is not None and ta < tb

        def start() -> None:
            nonlocal nxt
            label, client = order[nxt]
            nxt += 1
            first = threading.Event()
            began = time.monotonic()
            stats = self._health.stats

            def on_first() -> None:
                if not first.is_set():
                    stats.record(label, time.monotonic() - began)
                first.set()

            running[pool.submit(_call, client, messages, tools, on_first)] = (label, client, first)

        try:
            start()
            while running:
                newest = list(running.values())[-1]
                # With an answer in reserve, only a better model that is already answering
                # is still running: wait for it (quality first), ask nobody new.
                hedge = held is None and nxt < len(order) and not newest[2].is_set()
                # Wait about as long as this model usually takes to start answering.
                patience = self._health.stats.wait_for(newest[0], self._hedge_after)
                done, _ = wait(
                    list(running),
                    timeout=patience if hedge else None,
                    return_when=FIRST_COMPLETED,
                )
                if not done:
                    if newest[2].is_set():
                        continue  # it started answering meanwhile: let it finish
                    # Silent for too long: skip it for a while and ask the next one too.
                    self._health.mark_down(newest[0], newest[1])
                    self._fallback(newest[0], order[nxt][0])
                    start()
                    continue
                for fut in done:
                    label, client, _first = running.pop(fut)
                    try:
                        result = fut.result()
                    except ProviderError as exc:
                        errors.append(str(exc))
                        self._health.mark_down(label, client)
                        if not running and held is None and nxt < len(order):
                            self._fallback(label, order[nxt][0])
                            start()
                        continue
                    self._health.mark_up(label)
                    alive_better = [
                        other
                        for other, (olabel, _c, first) in running.items()
                        if first.is_set() and better(olabel, label)
                    ]
                    if alive_better and held is None:
                        held = (label, result)  # a better model is mid-answer: prefer it
                        for other in list(running):
                            if other not in alive_better:
                                running.pop(other)
                        break
                    return self._won(label, result, tools)
            if held is not None:
                return self._won(*held, tools)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        raise ProviderError("every model route failed: " + " | ".join(errors))

    def _won(self, label: str, result: Completion, tools: list[ToolSchema]) -> Completion:
        good = usable(result, tools)
        if good is not None:  # how usable its answers are counts in its skill score
            self._health.stats.record_quality(label, good)
        if label != self._chain[0][0] and self._on_backup and self.answered != label:
            self._on_backup(self._chain[0][0], label)
        self.answered = label
        return result

    def _fallback(self, src: str, dst: str) -> None:
        if self._on_fallback:
            self._on_fallback(src, dst)


def _no_tier(_label: str) -> int | None:
    return None


def _call(
    client: LLMClient,
    messages: list[Message],
    tools: list[ToolSchema],
    on_first: Callable[[], None],
) -> Completion:
    stream: Any = getattr(client, "complete_streaming", None)
    if callable(stream):
        return cast(Completion, stream(messages, tools, on_first))
    result = client.complete(messages, tools)
    on_first()
    return result
