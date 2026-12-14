"""Tool registry: specs by name, and their JSON schemas for the model."""

from __future__ import annotations

from collections.abc import Iterable

from sentinel.llm.types import ToolSchema
from sentinel.tools.contract import ToolSpec


class ToolRegistry:
    def __init__(self, specs: Iterable[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"tool '{spec.name}' is already registered")
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> list[str]:
        return list(self._specs)

    def schemas(self) -> list[ToolSchema]:
        return [
            ToolSchema(
                name=s.name,
                description=s.description,
                parameters=s.input_model.model_json_schema(),
            )
            for s in self._specs.values()
        ]
