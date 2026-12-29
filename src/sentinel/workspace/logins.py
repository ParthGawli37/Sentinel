"""Test-account logins for a project's site, kept in the OS keyring (rule 8).

Stored under the keyring name ``login:<project>``, or ``login:<project>:<role>`` for
one of several role logins (ADR-033). The password is only ever typed
into the page by the ``browser_login`` tool: it never goes into a prompt, chat
history, evidence or a report.
"""

from __future__ import annotations

import json
import re
from typing import Any, cast

from pydantic import BaseModel

from sentinel.workspace.keys import KeyStore


class SiteLogin(BaseModel):
    username: str
    password: str
    role: str = ""  # "" = the site's one login; else the role it signs in as (ADR-033)
    pick: str = ""  # the option to choose in the site's role dropdown at sign-in


def role_key(role: str) -> str:
    """'Society Manager' -> 'society-manager' (keyring names stay plain)."""
    return re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")


def _suffix(role: str) -> str:
    return f":{role_key(role)}" if role.strip() else ""


class LoginStore:
    def __init__(self, keys: KeyStore) -> None:
        self._keys = keys

    def get(self, project: str, role: str = "") -> SiteLogin | None:
        raw = self._keys.get(f"login:{project}{_suffix(role)}")
        if not raw:
            return None
        try:
            return SiteLogin.model_validate(json.loads(raw))
        except ValueError:
            return None

    def set(
        self, project: str, username: str, password: str, role: str = "", pick: str = ""
    ) -> None:
        value = SiteLogin(
            username=username, password=password, role=role.strip(), pick=pick.strip()
        ).model_dump_json()
        self._keys.set(f"login:{project}{_suffix(role)}", value)

    def passwords(self, project: str, roles: list[str]) -> list[str]:
        """Every saved password of a project, to mask in logs and prompts (rule 8)."""
        found = [self.get(project), *(self.get(project, r) for r in roles)]
        return [s.password for s in found if s is not None]

    def give_role(self, project: str, role: str, pick: str = "") -> SiteLogin | None:
        """Make the site's one login (saved before role logins) the login for ``role``,
        with its browser session; the password is not typed again. None if there is
        none, or the role already has its own login."""
        old = self.get(project)
        if old is None or not role.strip() or self.get(project, role) is not None:
            return None
        self.set(project, old.username, old.password, role, pick or old.pick)
        cookies = self._keys.get(cookie_name(project))
        if cookies:
            self._keys.set(cookie_name(project, role), cookies)
        self.delete(project)
        return self.get(project, role)

    def delete(self, project: str, role: str = "") -> bool:
        """Remove the saved login and the browser session that came with it."""
        self._keys.delete(cookie_name(project, role))
        return self._keys.delete(f"login:{project}{_suffix(role)}")


def cookie_name(project: str, role: str = "") -> str:
    """Each role keeps its own browser session, so two roles never share a login."""
    return f"cookies:{project}{_suffix(role)}"


_COOKIE_KEYS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")
# Windows Credential Manager holds at most 2560 bytes per entry.
MAX_COOKIE_BYTES = 2400


class SessionCookies:
    """A project's browser session cookies, kept in the OS keyring between runs so a
    login lasts from one run to the next (rule 8: never in files or logs). Only cookies
    of the project's own sites are kept."""

    def __init__(self, keys: KeyStore, project: str, hosts: list[str], role: str = "") -> None:
        self._keys = keys
        self._name = cookie_name(project, role)
        self._hosts = [h.lower().removeprefix("www.") for h in hosts if h]

    def _ours(self, domain: str) -> bool:
        d = domain.lower().lstrip(".").removeprefix("www.")
        return any(d == h or h.endswith("." + d) or d.endswith("." + h) for h in self._hosts)

    def load(self) -> list[dict[str, Any]]:
        raw = self._keys.get(self._name)
        if not raw:
            return []
        try:
            data: object = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(data, list):
            return []
        items: list[object] = list(data)  # pyright: ignore[reportUnknownArgumentType]
        return [cast(dict[str, Any], c) for c in items if isinstance(c, dict)]

    def save(self, cookies: list[dict[str, Any]]) -> None:
        kept = [
            {k: c[k] for k in _COOKIE_KEYS if k in c}
            for c in cookies
            if self._ours(str(c.get("domain", "")))
        ]
        value = json.dumps(kept, separators=(",", ":"))
        if not kept:
            self._keys.delete(self._name)
        elif len(value.encode()) <= MAX_COOKIE_BYTES:
            self._keys.set(self._name, value)

    def clear(self) -> None:
        self._keys.delete(self._name)
