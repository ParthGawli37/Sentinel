"""One answer typed in a real terminal. Ctrl+C is for copying there (ADR-063): it neither
answers nor closes anything. Esc leaves the question."""

from __future__ import annotations

import threading

from prompt_toolkit import prompt
from prompt_toolkit.application.current import get_app
from prompt_toolkit.formatted_text import StyleAndTextTuples
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.styles import Style

from sentinel.interfaces.cli import look

COPY_NOTE = "Ctrl+C copies the text you select."


class CopyKey:
    """Keeps Ctrl+C from ending the line; a note under it says what to use instead."""

    def __init__(self, instead: str) -> None:
        self._instead = instead
        self._at: str | None = None  # the line when it was pressed: typing on hides the note

    def add_to(self, keys: KeyBindings) -> None:
        @keys.add("c-c")
        @keys.add("<sigint>")
        def _pressed(event: KeyPressEvent) -> None:  # pyright: ignore[reportUnusedFunction]
            self._at = event.current_buffer.text
            event.app.invalidate()

    def forget(self) -> None:
        self._at = None

    def note(self) -> str:
        here = self._at is not None and self._at == get_app().current_buffer.text
        return f"{COPY_NOTE} {self._instead}" if here else ""


def typed(before: StyleAndTextTuples | str, *, secret: bool = False, esc: str = "cancel") -> str:
    """The line the person types. Raises EOFError when they press Esc (or close the input)."""
    keys, copy = KeyBindings(), CopyKey(f"Esc = {esc}.")
    copy.add_to(keys)

    @keys.add("escape")
    def _leave(event: KeyPressEvent) -> None:  # pyright: ignore[reportUnusedFunction]
        event.app.exit(exception=EOFError())

    def under() -> StyleAndTextTuples | None:
        note = copy.note()
        return [("class:quiet", note)] if note else None

    return prompt(
        before,
        is_password=secret,
        key_bindings=keys,
        bottom_toolbar=under,
        style=Style.from_dict({"bottom-toolbar": "noreverse", "quiet": look.QUIET}),
        # Asked from a run's own thread, where the browser may already have an event loop.
        in_thread=threading.current_thread() is not threading.main_thread(),
    )
