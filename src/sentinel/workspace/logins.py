"""Test-account logins for a project's site, kept in the OS keyring (rule 8).

Stored under the keyring name ``login:<project>``. The password is only ever typed
into the page by the ``browser_login`` tool: it never goes into a prompt, chat
history, evidence or a report.
"""

from __future__ import annotations

import json

from pydantic import BaseModel

from sentinel.workspace.keys import KeyStore


class SiteLogin(BaseModel):
    username: str
    password: str


class LoginStore:
    def __init__(self, keys: KeyStore) -> None:
        self._keys = keys

    def get(self, project: str) -> SiteLogin | None:
        raw = self._keys.get(f"login:{project}")
        if not raw:
            return None
        try:
            return SiteLogin.model_validate(json.loads(raw))
        except ValueError:
            return None

    def set(self, project: str, username: str, password: str) -> None:
        value = SiteLogin(username=username, password=password).model_dump_json()
        self._keys.set(f"login:{project}", value)

    def delete(self, project: str) -> bool:
        return self._keys.delete(f"login:{project}")
