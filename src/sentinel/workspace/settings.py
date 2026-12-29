"""Machine-wide settings: which provider/model routes serve each role (ADR-005)."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

ROLES = ("planner", "actor", "backup", "chat")
# backup: tried when a role's own models fail. chat: a fast model for talking in the chat
# (ADR-040), for everything that should be quick. Sentinel picks the models itself (ADR-054).


class Settings(BaseModel):
    roles: dict[str, list[str]] = Field(default_factory=dict[str, list[str]])
    # Roles whose models the person set by hand; Sentinel picks the others (ADR-054).
    by_hand: list[str] = Field(default_factory=list[str])
    show_browser: bool = False  # watch runs live in a browser window (/browser show)
    # Android (ADR-048): "" until the person chose; built-in, phone, bluestacks or other.
    phone: str = ""
    show_phone: bool = True  # Sentinel's own phone in a window, or hidden
    details: bool = False  # also show the technical side of each step (/details on)
    debug: bool = False  # DEBUG lines in sentinel.log (/debug on)
    # Skill tier of each model, 1 = best (`sentinel models tier ROUTE N`, ADR-021).
    tiers: dict[str, int] = Field(default_factory=dict[str, int])
    # What the person said should hold "from now on", in every chat (ADR-044).
    agreements: list[str] = Field(default_factory=list[str])
    last_project: str = ""  # opened again at the next start, with its chat (ADR-061)
    # Per project: the next step offered when it was last opened, so the next one differs.
    offered: dict[str, str] = Field(default_factory=dict[str, str])


class SettingsStore:
    def __init__(self, home: Path) -> None:
        self._path = home / "settings.json"

    def load(self) -> Settings:
        if not self._path.exists():
            return Settings()
        return Settings.model_validate_json(self._path.read_text("utf-8"))

    def save(self, settings: Settings) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
