"""Stopping and steering work that is under way (ADR-061).

One token goes with each piece of work. ``cancel`` stops it; ``say`` gives it something the
person typed meanwhile, which the agent reads before its next step.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from sentinel.core.errors import SentinelError


class StoppedError(SentinelError):
    """The person stopped it while Sentinel waited for something slow (a model)."""


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self.reason = ""
        self.instead = ""  # what the person wants done in place of this work
        self.talk = ""  # what was said in the chat before, for every part of the work
        self._said: list[str] = []
        self._heard = 0

    def cancel(self, reason: str = "cancelled by user") -> None:
        self.reason = reason
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def wait(self, seconds: float) -> bool:
        """Sleep up to ``seconds``; returns True at once if cancelled meanwhile."""
        return self._event.wait(max(seconds, 0))

    # -- steering ----------------------------------------------------------------------
    def say(self, text: str) -> None:
        """The person said something while the work goes on."""
        if text.strip():
            with self._lock:
                self._said.append(text.strip())

    def hear(self, since: int = 0) -> list[str]:
        """Everything said from number ``since`` on, now read by the work. Later parts of
        the same work start at 0 again: a correction counts for all of it."""
        with self._lock:
            self._heard = len(self._said)
            return self._said[since:]

    def waiting(self, since: int) -> bool:
        """Something was said after number ``since`` (not marked as read)."""
        with self._lock:
            return len(self._said) > since

    def unheard(self) -> list[str]:
        """Said, but the work ended before anything read it: the next messages."""
        with self._lock:
            left, self._heard = self._said[self._heard :], len(self._said)
            return left


def wait_for[T](work: Callable[[], T], cancel: CancellationToken) -> T:
    """The result of ``work``, or ``StoppedError`` as soon as the person stops it. What it was
    waiting for is left to end on its own and is not used."""
    if cancel.cancelled:
        raise StoppedError(cancel.reason)
    done = threading.Event()
    got: list[T] = []
    failed: list[BaseException] = []

    def run() -> None:
        try:
            got.append(work())
        except BaseException as exc:
            failed.append(exc)
        finally:
            done.set()

    threading.Thread(target=run, daemon=True).start()
    while not done.wait(0.05):
        if cancel.cancelled:
            raise StoppedError(cancel.reason)
    if cancel.cancelled:  # stopped as the answer came in: it is still not used
        raise StoppedError(cancel.reason)
    if failed:
        raise failed[0]
    return got[0]
