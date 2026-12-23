"""No click, tap or entry without intent (ADR-049): the model says which element it means,
by its words, and why the task needs it. Checked again just before acting."""

from __future__ import annotations

import re
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

UNNAMED = "unnamed"


def _must_say(schema: dict[str, Any]) -> None:
    """The model must give these; they have defaults only for older recorded steps."""
    wanted = [n for n in ("label", "why") if n in schema.get("properties", {})]
    schema["required"] = list(dict.fromkeys([*schema.get("required", []), *wanted]))


class Reasoned(BaseModel):
    """An action that needs a reason. A replay of recorded steps (``at`` is set) has its own:
    the person asked for the same steps again."""

    model_config = ConfigDict(json_schema_extra=_must_say)

    why: str = Field(
        default="",
        description="Which step of the task this is for, and what you expect to happen.",
    )

    @model_validator(mode="after")
    def _has_reason(self) -> Self:
        if getattr(self, "at", None) is None and not self.why.strip():
            raise ValueError(
                "say in `why` which step of the task needs this; never act just to see what happens"
            )
        return self


class Aimed(Reasoned):
    """An action on one element: it needs a reason and the element's words. A replay of
    recorded steps (``at`` is set) finds its element by the saved locators instead."""

    label: str = Field(
        default="",
        description="That element's words exactly as listed in the latest state, e.g. Save. "
        "For one listed without words: unnamed.",
    )

    @model_validator(mode="after")
    def _has_aim(self) -> Self:
        element = getattr(self, "element", None)
        if element and getattr(self, "at", None) is None and not self.label.strip():
            raise ValueError("say in `label` the element's words as listed in the latest state")
        return self


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[\u200b-\u200f\ufeff]", "", text).lower().split()).strip("'\". ")


def names(said: str, *actual: str) -> bool:
    """``said`` names the element that is called one of ``actual`` (its words, or its kind
    and words). Case and spaces do not matter; long texts may be cut."""
    said = _plain(said)
    known = [k for k in map(_plain, actual) if k]
    if not known:
        return said in ("", UNNAMED)
    return any(said == k or (len(said) >= 20 and k.startswith(said)) for k in known)


def changed(label: str, words: list[str]) -> bool:
    """The element no longer says what it said when the page was read. ``words``: its text
    now, then its other names. Numbers are ignored (counters and timers tick)."""

    def bare(text: str) -> str:
        return " ".join(re.sub(r"\d+", "", _plain(text)).split())

    was, now = bare(label), [w for w in map(bare, words) if w]
    if not was or not words or not bare(words[0]):
        return False  # nothing to compare: icons and fields
    return not any(was in w or w in was for w in now)
