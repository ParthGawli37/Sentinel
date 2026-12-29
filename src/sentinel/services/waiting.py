"""A sign of life while one long model answer is awaited, so a wait never looks stuck."""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager

from sentinel.ports.contracts import ProgressEvent, ProgressSink

EVERY = 15.0  # seconds between two signs


@contextmanager
def still_waiting(sink: ProgressSink, every: float | None = None) -> Generator[None]:
    """Says how long it has been, every ``every`` seconds, until the block ends."""
    done = threading.Event()
    began = time.monotonic()

    def tick() -> None:
        while not done.wait(EVERY if every is None else every):
            took = time.monotonic() - began
            sink.publish(
                ProgressEvent(
                    kind="document.wait", message=f"Waiting for the model's answer, {took:.0f} s"
                )
            )

    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    try:
        yield
    finally:
        done.set()
        ticker.join()
