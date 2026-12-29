"""SettingsService: every setting in one place, for the settings mode (ADR-047).

The interface shows ``lines`` and asks for the values (keys and passwords hidden);
``command`` says what a number or plain words mean there; ``stamp`` tells whether
anything really changed, so Sentinel restarts only when it has to.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from sentinel.services.chat import ChatService, browser_choice
from sentinel.services.logs import LogService
from sentinel.services.providers import ProviderService
from sentinel.services.words import plain_command
from sentinel.workspace.settings import SettingsStore

Switch = Literal["browser", "details", "debug"]

# What a person types for each setting, besides its number.
_NAMES: list[tuple[str, str]] = [
    ("keys", r"(?:api\s+)?keys?"),
    ("models", r"(?:ai\s+)?models?"),
    ("login", r"(?:test\s+|role\s+|saved\s+)?(?:logins?|accounts?|roles?|passwords?)"),
    ("browser", r"browser(?:\s+window)?"),
    ("details", r"(?:technical\s+)?details?"),
    ("debug", r"(?:detailed\s+|debug\s+)?(?:logs?|debug)"),
]
_VERB = r"(?:(?:please|change|set|edit|open|show|pick|choose|add|update)\s+)*"
_WORDS = r"(?:(?:the|my|your|a|an|new|another)\s+)*"
_NAMED = [(key, re.compile(rf"^{_VERB}{_WORDS}{what}$", re.IGNORECASE)) for key, what in _NAMES]
_DONE = re.compile(
    r"^/?(?:0|done|exit|quit|close|finish(?:ed)?|save(?:\s+and\s+restart)?|restart|"
    r"(?:go\s+)?back(?:\s+to\s+(?:the\s+)?chat)?|leave(?:\s+settings)?|that'?s\s+(?:all|it))$",
    re.IGNORECASE,
)
_OWN = {"keys", "models", "login", "logout", "browser", "details", "debug"}


class SettingLine(BaseModel):
    key: str
    label: str
    value: str  # as it is now; never a key or a password


class SettingsService:
    def __init__(
        self,
        home: Path,
        providers: ProviderService,
        chat: ChatService,
        secrets: Callable[[], Iterable[str]],
        logs: LogService,
    ) -> None:
        self._store = SettingsStore(home)
        self._providers = providers
        self._chat = chat
        self._secrets = secrets
        self._logs = logs

    def lines(self, project: str) -> list[SettingLine]:
        """Every setting with its value now, in the order they are numbered."""
        saved = self._store.load()
        routes = self._providers.routes()
        keys = [p.label for p in self._providers.status() if p.key_env and p.configured]
        by_hand = self._providers.by_hand()

        def job(role: str, unset: str) -> str:
            return (_models(routes[role]) or unset) + (" (your choice)" if role in by_hand else "")

        models = [
            "picked by Sentinel" if not by_hand else "partly picked by you",
            f"quick replies: {job('chat', 'same as demanding work')}",
            f"demanding work: {job('planner', 'same as steps')}",
            f"steps: {job('actor', 'not chosen yet')}",
            f"spare: {job('backup', 'none')}",
        ]
        values = [
            ("keys", "API keys", ", ".join(keys) or "none yet"),
            ("models", "Models", "; ".join(models)),
            ("login", "Test logins", self._logins(project)),
            ("browser", "Browser window", "shown live" if saved.show_browser else "hidden"),
            ("details", "Technical details on screen", "on" if saved.details else "off"),
            ("debug", "Extra detail in the log", "on" if saved.debug else "off"),
        ]
        return [SettingLine(key=k, label=label, value=v) for k, label, v in values]

    def _logins(self, project: str) -> str:
        if not project:
            return "open a site first, or pick one here"
        users = self._chat.saved_users(project)
        shown = [f"{role}: {user}" if role else user for role, user in users]
        return f"{project}: " + (", ".join(shown) or "none yet")

    def command(self, project: str, text: str) -> str:
        """What was typed in settings mode, as a command: "/keys groq", "/login Tenant",
        "/done", "/settings" (show them again), or "" when it is no setting."""
        text = " ".join(text.split()).strip(" .!")
        if not text or text.lower() in ("/settings", "settings", "help", "?"):
            return "/settings"
        if _DONE.match(text):
            return "/done"
        keys = [key for key, _ in _NAMES]
        if text.isdigit():
            return f"/{keys[int(text) - 1]}" if 1 <= int(text) <= len(keys) else ""
        for key, pattern in _NAMED:
            if pattern.match(text):
                return f"/{key}"
        if choice := browser_choice(text):
            return f"/browser {choice}"
        if project and (ask := self._chat.login_ask(project, text)):
            return f"/{'logout' if ask.forget else 'login'} {ask.role}".strip()
        command = text if text.startswith("/") else plain_command(text)
        return command if command[1:].split(" ", 1)[0].lower() in _OWN else ""

    def switch(self, name: Switch, on: bool | None = None) -> bool:
        """Turn one of the on/off settings on or off (None: the other way). Saved, so it
        holds after a restart."""
        saved = self._store.load()
        field = "show_browser" if name == "browser" else name
        value = (not getattr(saved, field)) if on is None else on
        self._store.save(saved.model_copy(update={field: value}))
        if name == "debug":
            self._logs.set_debug(value)
        return value

    def is_on(self, name: Switch) -> bool:
        saved = self._store.load()
        return {"browser": saved.show_browser, "details": saved.details, "debug": saved.debug}[name]

    def use_model(self, role: str, provider: str = "", model: str = "") -> None:
        """The model for one job; with no model, Sentinel picks it again (ADR-054)."""
        self._providers.set_routes(role, [f"{provider}:{model}"] if model else [])

    def stamp(self, project: str) -> str:
        """Differs once any setting, key or login has changed. A fingerprint only: no
        secret can be read back from it, and it is never stored."""
        parts = [
            self._store.load().model_dump_json(),
            *sorted(self._secrets()),
            *(f"{role}={user}" for role, user in self._chat.saved_users(project)),
        ]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _models(routes: list[str]) -> str:
    return ", then ".join(routes)
