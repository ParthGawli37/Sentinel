"""The default decision matrix (blueprint 10.2) plus per-task grants."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum


class Permission(StrEnum):
    OBSERVE = "observe"
    READ = "read"
    ANALYSE = "analyse"
    EXECUTE = "execute"
    WRITE = "write"
    MODIFY = "modify"
    DELETE = "delete"


class EnvClass(StrEnum):
    LOCAL = "local"
    STAGING = "staging"
    PRODUCTION = "production"
    UNCLASSIFIED = "unclassified"


class Decision(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


_P = Permission
_D = Decision
_LOOK = (_P.OBSERVE, _P.READ, _P.ANALYSE)
_CHANGE = (_P.WRITE, _P.MODIFY)

_MATRIX: dict[EnvClass, dict[Permission, Decision]] = {
    EnvClass.LOCAL: {
        **dict.fromkeys(_LOOK, _D.ALLOW),
        _P.EXECUTE: _D.ALLOW,
        **dict.fromkeys(_CHANGE, _D.ASK),
        _P.DELETE: _D.ASK,
    },
    EnvClass.STAGING: {
        **dict.fromkeys(_LOOK, _D.ALLOW),
        _P.EXECUTE: _D.ASK,
        **dict.fromkeys(_CHANGE, _D.ASK),
        _P.DELETE: _D.ASK,
    },
    EnvClass.PRODUCTION: {
        _P.OBSERVE: _D.ALLOW,
        _P.READ: _D.ALLOW,
        _P.ANALYSE: _D.ASK,
        _P.EXECUTE: _D.DENY,
        **dict.fromkeys(_CHANGE, _D.DENY),
        _P.DELETE: _D.DENY,
    },
    EnvClass.UNCLASSIFIED: {
        **dict.fromkeys(_LOOK, _D.ASK),
        _P.EXECUTE: _D.DENY,
        **dict.fromkeys(_CHANGE, _D.DENY),
        _P.DELETE: _D.DENY,
    },
}


class PolicyEngine:
    """Decides allow, ask or deny for a permission on a target environment.

    ``grants`` are permissions the user granted for this task. A grant turns ASK into
    ALLOW, and turns a production DENY into ALLOW, except Delete on production, which
    is never allowed (blueprint 10.2).
    """

    def __init__(self, grants: Iterable[Permission] = ()) -> None:
        self._grants = frozenset(grants)

    def decide(self, permission: Permission, env: EnvClass) -> Decision:
        base = _MATRIX[env][permission]
        if permission not in self._grants or base is Decision.ALLOW:
            return base
        if env is EnvClass.PRODUCTION and permission is Permission.DELETE:
            return Decision.DENY
        if env is EnvClass.UNCLASSIFIED and base is Decision.DENY:
            return Decision.DENY
        return Decision.ALLOW
