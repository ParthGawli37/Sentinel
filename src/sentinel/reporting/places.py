"""Which module and page of the app a test case is about, and results grouped by them.

Read from the records only: the page addresses its run was on, the app's menu, else the
words of the case itself. Every report uses this, so they all have the same sections.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple
from urllib.parse import urlsplit

from sentinel.evidence.store import EvidenceItem
from sentinel.history.cases import TestCase
from sentinel.workspace.knowledge import NavItem, Workflow

_URL = re.compile(r"(?:https?|android)://\S+")
# Parts of an address that name no page: the app's root, a language, an ID.
_NO_NAME = re.compile(
    r"^(?:app|web|main|public|home|[a-z]{2}(?:-[a-z]{2})?|v\d+|\d+|index(?:\.\w+)?|"
    r"[0-9a-f-]{16,}|(?=\w*\d)\w{12,}|new|edit|view|add|create|details?)$",
    re.IGNORECASE,
)

_WHOLE = re.compile(r"\b(?:whole|entire|everything|all)\b", re.IGNORECASE)  # "the whole app"


class Place(NamedTuple):
    module: str
    page: str = ""  # "" when the module is one page

    @property
    def name(self) -> str:
        """The page's heading under its module."""
        return self.page or self.module


class Group[T](NamedTuple):
    """One page of a module with its results."""

    place: Place
    items: list[T]


def _path(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path
    if parts.fragment.lstrip("!").startswith("/"):  # "/#/bills"
        path = parts.fragment.lstrip("!").split("?", 1)[0]
    return "/" + path.strip("/").lower()


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]|\band\b", "", name.lower())


def _place(module: str, page: str = "") -> Place:
    module, page = " ".join(module.split()), " ".join(page.split())
    return Place(module or "General", "" if _key(page) == _key(module) else page)


class Places:
    """Finds the module and page of cases for one project."""

    def __init__(self, menu: Sequence[NavItem], workflows: Sequence[Workflow] = ()) -> None:
        self._by_path: dict[str, Place] = {}
        self._names: dict[str, str] = {}
        self._known: list[Place] = []
        for item in menu:
            self._know(_place(item.parent or item.label, item.label), item.url)
        for flow in workflows:
            module, _, page = flow.module.partition(" > ")
            self._know(_place(module, page), flow.url)

    def _know(self, place: Place, url: str) -> None:
        if place not in self._known:
            self._known.append(place)
        for name in place:
            if name:
                self._names.setdefault(_key(name), name)
        if url and (path := _path(url)) != "/":
            self._by_path.setdefault(path, place)

    def of_url(self, url: str) -> Place | None:
        """The menu item an address belongs to, else names made from the address."""
        if url.startswith("android://"):
            return None
        path = _path(url)
        known = [p for p in self._by_path if path == p or path.startswith(p + "/")]
        if known:
            return self._by_path[max(known, key=len)]
        words = [w for w in path.strip("/").split("/") if w and not _NO_NAME.match(w)]
        if not words:
            return None
        names = [
            self._names.get(_key(w), re.sub(r"\.\w+$|[-_]+", " ", w).strip().title())
            for w in words[:2]
        ]
        return _place(names[0], names[1] if len(names) > 1 else "")

    def _said_module(self, case: TestCase) -> str:
        area = "" if _WHOLE.search(case.area) else case.area
        text = case.scenario or area or "General"
        for sep in (" > ", " - ", ": "):
            if sep in text:
                return text.split(sep, 1)[0]
        return area or text

    def of_words(self, case: TestCase) -> Place:
        """For a case that has not run: the menu item its words name."""
        words = " ".join([case.area, case.scenario, case.title, *case.steps]).lower()
        said = f" {re.sub(r'[^a-z0-9]+', ' ', words)} "

        def named(name: str) -> bool:
            word = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            return bool(word) and f" {word} " in said

        for place in self._known:
            if place.page and named(place.module) and named(place.page):
                return place
        module = self._said_module(case)
        return _place(self._names.get(_key(module), module))

    def of(self, case: TestCase, evidence: Iterable[EvidenceItem] = ()) -> Place:
        """Where the case spent its run: the page most of its pictures show, the later one
        when two are even. (The login and the start page are only passed through.) A case
        that names a module of the app stays in it, also when it never got there."""
        seen: list[Place] = []
        for e in evidence:
            if e.kind == "screenshot" and (m := _URL.search(e.note)):
                place = self.of_url(m.group(0))
                if place is not None:
                    seen.append(place)
        said = _key(self._said_module(case))
        if any(_key(p.module) == said for p in self._known):
            seen = [p for p in seen if _key(p.module) == said]
        if not seen:
            return self.of_words(case)
        times = Counter(seen)
        most = max(times.values())
        return next(p for p in reversed(seen) if times[p] == most)


def grouped[T](items: Iterable[T], place: Callable[[T], Place]) -> list[tuple[str, list[Group[T]]]]:
    """Every module with its pages, and every page with its items, as they first come."""
    modules: dict[str, dict[Place, list[T]]] = {}
    for item in items:
        at = place(item)
        modules.setdefault(at.module, {}).setdefault(at, []).append(item)
    return [(name, [Group(p, found) for p, found in pages.items()])
            for name, pages in modules.items()]  # fmt: skip
