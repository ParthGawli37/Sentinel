"""What was found at launch: the models worth using and the work each one gets (ADR-054)."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field, ValidationError


class ModelCatalog(BaseModel):
    at: str = ""  # when the providers were last asked for their models
    found: dict[str, list[str]] = Field(default_factory=dict[str, list[str]])  # by provider
    picks: dict[str, list[str]] = Field(default_factory=dict[str, list[str]])  # by role
    # Models that did not answer their test, and when: not asked again for a day.
    silent: dict[str, str] = Field(default_factory=dict[str, str])


class CatalogStore:
    def __init__(self, home: Path) -> None:
        self._path = home / "models.json"

    def load(self) -> ModelCatalog:
        try:
            return ModelCatalog.model_validate_json(self._path.read_text("utf-8"))
        except (OSError, ValidationError):
            return ModelCatalog()  # it is found again at the next launch

    def save(self, catalog: ModelCatalog) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(catalog.model_dump_json(indent=1), encoding="utf-8")
