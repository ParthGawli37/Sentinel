"""Action-level risk (ADR-024): what a click would do, judged from what the element says.

A browser click is EXECUTE whatever it clicks. Clicking a menu link and clicking
"Delete employee" or "Pay now" are not the same, so a click on an element whose words
say it deletes, moves money or sends something to real people is raised to a stronger
permission. That permission is "ask" on local and staging sites (so unattended runs, which
cannot ask, skip it) and "deny" on production (blueprint 10.2).
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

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
    "trash",
    "bin",
    "discard",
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


# Buttons that only say "yes": they do whatever the dialog they are in asks.
_GENERIC = re.compile(
    r"^(?:yes|ok|okay|confirm|continue|proceed|submit|sure|i'?m sure|i am sure|agree|accept|"
    r"done|apply|go|yes,? (?:i'?m sure|continue|proceed|confirm)|confirm and continue)$",
    re.IGNORECASE,
)
_INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")


def is_generic_confirm(label: str) -> bool:
    return bool(_GENERIC.match(" ".join(_clean(label).strip(" .!?").split())))


def _clean(text: str) -> str:
    """Drop zero-width and soft-hyphen characters, so "De\u200blete" reads as Delete;
    split camelCase ids (deleteUser -> delete User)."""
    text = _INVISIBLE.sub("", text)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)


def assess_click(label: str, words: list[str], dialog: str = "") -> tuple[Permission, str] | None:
    """Risk of clicking an element: its label and live words (ids, classes, icons, link);
    for a button that only says "yes"/"OK"/"confirm", also the dialog it confirms."""
    found = assess(label, *words)
    if found is None and dialog and is_generic_confirm(label):
        found = assess(dialog)
        if found is not None:
            found = (found[0], f"{found[1]}, confirmed in a dialog")
    return found


def assess(*texts: str) -> tuple[Permission, str] | None:
    """The stronger permission a click needs, with the reason; None for an ordinary one.

    >>> assess("Delete employee")
    (<Permission.DELETE: 'delete'>, "deletes data ('Delete')")
    """
    for pattern, permission, why in _PATTERNS:
        for text in texts:
            if text and (m := pattern.search(_clean(text))):
                return permission, f"{why} ('{m.group(0)}')"
    return None


def assess_url(url: str) -> tuple[Permission, str] | None:
    """Opening or fetching a link like ``/users/7/delete`` or ``?action=remove`` is the
    same as clicking it: a GET can delete data on a badly built site (ADR-024)."""
    parts = urlsplit(url)
    found = assess(unquote(parts.path), unquote(parts.query))
    # Only deleting: opening /checkout or /blog/post/1 just shows a page; paying or
    # sending needs a button press, which the click check covers.
    if found is None or found[0] is not Permission.DELETE:
        return None
    return found[0], f"{found[1]} in the address"
