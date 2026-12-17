"""Action-level risk (ADR-024): what a click would do, judged from what the element says.

A browser click is EXECUTE whatever it clicks. Clicking a menu link and clicking
"Delete employee" or "Pay now" are not the same, so a click on an element whose words
say it deletes, moves money or sends something to real people is raised to a stronger
permission. That permission is "ask" on local and staging sites (so unattended runs, which
cannot ask, skip it) and "deny" on production (blueprint 10.2).
"""

from __future__ import annotations

import re

from sentinel.policy.engine import Permission

# Whole words or phrases, matched case-insensitively on the element's label, id and link.
_DELETE = (
    "delete",
    "remove",
    "erase",
    "destroy",
    "purge",
    "wipe",
    "terminate",
    "deactivate",
    "close account",
    "delete account",
    "cancel subscription",
    "unsubscribe",
)
_MONEY = (
    "pay",
    "pay now",
    "purchase",
    "buy",
    "buy now",
    "checkout",
    "check out",
    "place order",
    "confirm order",
    "complete order",
    "complete purchase",
    "transfer",
    "refund",
    "charge",
    "donate",
    "withdraw",
    "deposit",
    "subscribe",
    "confirm payment",
    "make payment",
    "submit payment",
    "complete payment",
)
_NOTIFY = (
    "send", "send email", "email", "notify", "invite", "publish", "broadcast", "post",
    "share",
)  # fmt: skip

_KINDS: tuple[tuple[tuple[str, ...], Permission, str], ...] = (
    (_DELETE, Permission.DELETE, "deletes data"),
    (_MONEY, Permission.MODIFY, "moves money"),
    (_NOTIFY, Permission.MODIFY, "sends to real people"),
)


def _pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    alts = sorted((re.escape(w).replace(r"\ ", r"[\s_-]+") for w in words), key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(alts) + r")(?![a-z0-9])", re.IGNORECASE)


_PATTERNS = [(_pattern(words), perm, why) for words, perm, why in _KINDS]


def assess(*texts: str) -> tuple[Permission, str] | None:
    """The stronger permission a click needs, with the reason; None for an ordinary one.

    >>> assess("Delete employee")
    (<Permission.DELETE: 'delete'>, "deletes data ('Delete')")
    """
    for pattern, permission, why in _PATTERNS:
        for text in texts:
            if text and (m := pattern.search(text)):
                return permission, f"{why} ('{m.group(0)}')"
    return None
