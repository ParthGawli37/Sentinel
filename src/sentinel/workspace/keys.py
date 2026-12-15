"""API keys in the OS keyring (CLAUDE.md rule 8). Windows: Credential Manager.

Keys are stored under the service name ``sentinel`` with the provider name
(``nim``, ``groq``...) as the user name. Values never leave this module except
to the provider client and the redactor.
"""

from __future__ import annotations

from typing import Protocol

SERVICE = "sentinel"


class KeyStore(Protocol):
    def get(self, provider: str) -> str | None: ...
    def set(self, provider: str, value: str) -> None: ...
    def delete(self, provider: str) -> bool: ...


class KeyringStore:
    """The real OS keyring. Without a usable backend it reads as empty."""

    def get(self, provider: str) -> str | None:
        import keyring
        from keyring.errors import KeyringError

        try:
            return keyring.get_password(SERVICE, provider) or None
        except KeyringError:
            return None

    def set(self, provider: str, value: str) -> None:
        import keyring

        keyring.set_password(SERVICE, provider, value)

    def delete(self, provider: str) -> bool:
        import keyring
        from keyring.errors import KeyringError, PasswordDeleteError

        try:
            keyring.delete_password(SERVICE, provider)
        except PasswordDeleteError:
            return False
        except KeyringError:
            return False
        return True


class MemoryKeyStore:
    """For tests and for turning the keyring off (``SENTINEL_KEYRING=off``)."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, provider: str) -> str | None:
        return self.values.get(provider)

    def set(self, provider: str, value: str) -> None:
        self.values[provider] = value

    def delete(self, provider: str) -> bool:
        return self.values.pop(provider, None) is not None
