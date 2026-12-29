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
- No paying for unused answers (ADR-023): once an answer is chosen, every other request
  still running is stopped (its stream is closed), and the tokens each request used are
  counted per model, with the ones whose answer was not used counted as wasted.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any, cast

from sentinel.core.errors import ProviderError
from sentinel.llm.client import AbandonedError, LLMClient, StopSignal
from sentinel.llm.exam import usable
from sentinel.llm.stats import ModelStats
from sentinel.llm.types import Completion, Message, ToolSchema

log = logging.getLogger(__name__)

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
        patience: float | None = None,
    ) -> None:
        """``patience``: never wait longer than this for a first word before asking the
        next route too, however slow the model usually is (quick replies, ADR-054)."""
        if not chain:
            raise ValueError("a router needs at least one route")
        self._chain = chain
        self._on_fallback = on_fallback
        self._on_backup = on_backup  # (primary, the backup that answered)
        self._health = health or RouteHealth()
        self._hedge_after = hedge_after
        self._patience = patience
        self._tier: Callable[[str], int | None] = tier or _no_tier
        self.answered = ""
        self.spoke = ""

    @property
    def labels(self) -> list[str]:
        return [label for label, _ in self._chain]

    def complete(
        self,
        messages: list[Message],
        tools: list[ToolSchema],
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        """``on_text``: called with the answer's text as it is written, from the first
        route that starts writing; ``spoke`` names that route (ADR-040)."""
        self.spoke = ""
        speaking = threading.Lock()
        up = [r for r in self._chain if not self._health.is_down(r[0])]
        order = up + [r for r in self._chain if r not in up]
        errors: list[str] = []
        pool = ThreadPoolExecutor(max_workers=len(order))
        running: dict[Future[Completion], _Request] = {}
        nxt = 0
        held: tuple[_Request, Completion] | None = None  # a weaker answer, kept in reserve
        stats = self._health.stats
        began_all = time.monotonic()

        def better(a: str, b: str) -> bool:
            ta, tb = self._tier(a), self._tier(b)
            return ta is not None and tb is not None and ta < tb

        def start() -> None:
            nonlocal nxt
            label, client = order[nxt]
            nxt += 1
            req = _Request(label, client, stats)
            began = time.monotonic()

            def on_first() -> None:
                if not req.first.is_set():
                    stats.record(label, time.monotonic() - began)
                req.first.set()

            def heard(text: str, label: str = label) -> None:
                with speaking:
                    if not self.spoke:
                        self.spoke = label  # the first route to write is the one shown
                    if self.spoke != label or on_text is None:
                        return
                on_text(text)

            live = heard if on_text is not None else None
            running[pool.submit(req.call, messages, tools, on_first, live)] = req

        def drop(fut: Future[Completion]) -> None:
            running.pop(fut).abandon()

        try:
            start()
            while running:
                newest = list(running.values())[-1]
                # With an answer in reserve, only a better model that is already answering
                # is still running: wait for it (quality first), ask nobody new.
                hedge = held is None and nxt < len(order) and not newest.first.is_set()
                # Wait about as long as this model usually takes to start answering.
                patience = stats.wait_for(newest.label, self._hedge_after)
                if self._patience is not None:
                    patience = min(patience, self._patience)
                done, _ = wait(
                    list(running),
                    timeout=patience if hedge else None,
                    return_when=FIRST_COMPLETED,
                )
                if not done:
                    if newest.first.is_set():
                        continue  # it started answering meanwhile: let it finish
                    # Silent for too long: skip it for a while and ask the next one too.
                    self._health.mark_down(newest.label, newest.client)
                    log.warning(
                        "Model %s silent for %.0f s; also asking %s",
                        newest.label, patience, order[nxt][0],
                    )  # fmt: skip
                    self._fallback(newest.label, order[nxt][0])
                    start()
                    continue
                for fut in done:
                    req = running.pop(fut)
                    try:
                        result = fut.result()
                    except ProviderError as exc:
                        errors.append(str(exc))
                        log.warning("Model %s failed: %s", req.label, exc)
                        self._health.mark_down(req.label, req.client)
                        if not running and held is None and nxt < len(order):
                            self._fallback(req.label, order[nxt][0])
                            start()
                        continue
                    self._health.mark_up(req.label)
                    alive_better = [
                        other
                        for other, o in running.items()
                        if o.first.is_set() and better(o.label, req.label)
                    ]
                    if alive_better and held is None:
                        held = (req, result)  # a better model is mid-answer: prefer it
                        for other in list(running):
                            if other not in alive_better:
                                drop(other)
                        break
                    if held is not None:
                        held[0].settle(used=False)  # the better model's answer is used
                    req.settle(used=True)
                    return self._won(req.label, result, tools, began_all)
            if held is not None:
                held[0].settle(used=True)
                return self._won(held[0].label, held[1], tools, began_all)
        finally:
            for fut in list(running):
                drop(fut)  # nobody needs these answers any more: stop paying for them
            pool.shutdown(wait=False, cancel_futures=True)
        log.error("Every model route failed: %s", " | ".join(errors))
        raise ProviderError("every model route failed: " + " | ".join(errors))

    def _won(
        self, label: str, result: Completion, tools: list[ToolSchema], began: float = 0.0
    ) -> Completion:
        u = result.usage
        log.info(
            "Model %s answered in %.1f s (%d tokens in, %d out%s)%s",
            label,
            time.monotonic() - began if began else 0.0,
            u.input_tokens,
            u.output_tokens,
            ", estimated" if u.estimated else "",
            " [backup]" if label != self._chain[0][0] else "",
        )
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


class _Request:
    """One request to one route. Its tokens are counted exactly once: as used when the
    router picks its answer, as wasted when it was stopped or its answer was not used
    (ADR-023). The lock makes "answer arrived" and "no longer needed" race-free."""

    def __init__(self, label: str, client: LLMClient, stats: ModelStats) -> None:
        self.label, self.client, self._stats = label, client, stats
        self.first = threading.Event()
        self.stop = StopSignal()
        self._lock = threading.Lock()
        self._result: Completion | None = None
        self._counted = False

    def call(
        self,
        messages: list[Message],
        tools: list[ToolSchema],
        on_first: Callable[[], None],
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        try:
            result = _call(self.client, messages, tools, on_first, self.stop, on_text)
        except AbandonedError as exc:
            with self._lock:
                self._count(exc.usage.input_tokens, exc.usage.output_tokens, True,
                            exc.usage.estimated)  # fmt: skip
            raise
        with self._lock:
            self._result = result
            if self.stop.is_set():  # finished after it was no longer needed
                self._count_result(wasted=True)
        return result

    def abandon(self) -> None:
        self.stop.set()  # closes its stream, if it is still open
        with self._lock:
            if self._result is not None:
                self._count_result(wasted=True)

    def settle(self, *, used: bool) -> None:
        with self._lock:
            self._count_result(wasted=not used)

    def _count_result(self, *, wasted: bool) -> None:
        if self._result is not None:
            u = self._result.usage
            self._count(u.input_tokens, u.output_tokens, wasted, u.estimated)

    def _count(self, tokens_in: int, tokens_out: int, wasted: bool, estimated: bool) -> None:
        if self._counted:
            return
        self._counted = True
        self._stats.record_usage(
            self.label, tokens_in, tokens_out, wasted=wasted, estimated=estimated
        )


def _call(
    client: LLMClient,
    messages: list[Message],
    tools: list[ToolSchema],
    on_first: Callable[[], None],
    stop: StopSignal,
    on_text: Callable[[str], None] | None = None,
) -> Completion:
    stream: Any = getattr(client, "complete_streaming", None)
    if callable(stream):
        if on_text is None:
            return cast(Completion, stream(messages, tools, on_first, stop))
        return cast(Completion, stream(messages, tools, on_first, stop, on_text))
    result = client.complete(messages, tools)  # cannot be stopped; counted when it ends
    on_first()
    if on_text is not None and result.message.content:
        on_text(result.message.content)
    return result
