"""Check that stopping a streamed answer really ends the request (ADR-023).

Run on your own PC with your saved keys (it makes 3 small requests to one model):

    uv run python scripts/check_stream_cancel.py            # your planner model
    uv run python scripts/check_stream_cancel.py nim:MODEL  # or any route

What it shows, and what it cannot:
- Sentinel's side (measured): how fast Sentinel stops reading and closes the connection
  after it is told to stop, both mid-answer and while still waiting for the first token,
  compared with how long the full answer takes. Whether the provider sends usage in
  streams is shown too.
- The provider's side (not visible from here): whether the provider stops generating and
  billing once the connection closes. That depends on the provider; compare your credits
  or usage page before and after this check.
"""

from __future__ import annotations

import sys
import threading
import time

from sentinel.llm.client import AbandonedError, StopSignal
from sentinel.llm.types import Message
from sentinel.services.factory import build_services

PROMPT = "Count from 1 to 400, one number per line, nothing else."
STOP_AFTER = 15  # chunks


def main() -> int:
    services = build_services()
    spec = sys.argv[1] if len(sys.argv) > 1 else (services.providers.routes()["planner"] or [""])[0]
    if not spec:
        print("No planner model set. Pass a route, e.g. nim:MODEL")
        return 2
    client = services.providers.client(spec)
    msgs = [Message(role="user", content=PROMPT)]
    print(f"Model: {spec}")

    # 1. The full answer, for comparison (and: does the provider send usage in streams?)
    began = time.monotonic()
    first: list[float] = []
    full = client.complete_streaming(msgs, [], lambda: first.append(time.monotonic() - began))
    took = time.monotonic() - began
    print(
        f"1. Full answer: {took:.1f} s (first token after {first[0]:.1f} s), "
        f"{full.usage.output_tokens} output tokens, usage "
        + ("ESTIMATED (provider sent none)" if full.usage.estimated else "sent by the provider")
    )

    # 2. Stop mid-answer, after a few chunks.
    stop, chunks = StopSignal(), [0]
    stopped_at: list[float] = []

    def count() -> None:
        chunks[0] += 1

    def watch() -> None:  # sets stop once the answer is under way
        while chunks[0] == 0:
            time.sleep(0.01)
        time.sleep(0.5)
        stopped_at.append(time.monotonic())
        stop.set()

    began = time.monotonic()
    threading.Thread(target=watch, daemon=True).start()
    try:
        client.complete_streaming(msgs, [], count, stop)
        print("2. Mid-answer stop: NOT stopped, the whole answer arrived")
    except AbandonedError as exc:
        ended = time.monotonic()
        print(
            f"2. Mid-answer stop: ended {1000 * (ended - stopped_at[0]):.0f} ms after the stop, "
            f"{ended - began:.1f} s in (full answer: {took:.1f} s); counted as wasted: "
            f"~{exc.usage.input_tokens} in + ~{exc.usage.output_tokens} out tokens"
        )

    # 3. Stop while still waiting for the first token.
    stop = StopSignal()
    wait = max(0.05, first[0] / 2)
    timer = threading.Timer(wait, stop.set)
    began = time.monotonic()
    timer.start()
    try:
        client.complete_streaming(msgs, [], lambda: None, stop)
        print("3. Stop before the first token: NOT stopped, the whole answer arrived")
    except AbandonedError:
        ended = time.monotonic() - began
        print(
            f"3. Stop before the first token: ended {1000 * (ended - wait):.0f} ms after the "
            f"stop (stop sent at {wait:.2f} s)"
        )
    print(
        "Sentinel's side is above. Whether the provider also stopped generating and billing "
        "cannot be seen from here: check its credits or usage page."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
