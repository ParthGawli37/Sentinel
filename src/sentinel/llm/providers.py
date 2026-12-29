"""Known OpenAI-compatible providers (ADR-005). Model IDs are never listed here."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel

from sentinel.core.errors import ConfigError


class ProviderConfig(BaseModel):
    name: str
    label: str
    base_url: str
    key_env: str | None
    local: bool = False
    # A web search the provider runs itself (ADR-042): the built-in tool's type, and which
    # of its models can use it (a pattern matched against the provider's own list).
    search_tool: str = ""
    search_models: str = ""


PROVIDERS: dict[str, ProviderConfig] = {
    p.name: p
    for p in (
        ProviderConfig(
            name="nim",
            label="NVIDIA NIM (hosted)",
            base_url="https://integrate.api.nvidia.com/v1",
            key_env="NVIDIA_API_KEY",
        ),
        ProviderConfig(
            name="groq",
            label="Groq",
            base_url="https://api.groq.com/openai/v1",
            key_env="GROQ_API_KEY",
            search_tool="browser_search",
            search_models=r"gpt-oss-\d+b$",
        ),
        ProviderConfig(
            name="openrouter",
            label="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            key_env="OPENROUTER_API_KEY",
        ),
        ProviderConfig(
            name="ollama",
            label="Ollama (local, optional)",
            base_url="http://127.0.0.1:11434/v1",
            key_env=None,
            local=True,
        ),
    )
}


def get_provider(name: str) -> ProviderConfig:
    try:
        return PROVIDERS[name]
    except KeyError:
        known = ", ".join(PROVIDERS)
        raise ConfigError(f"Unknown provider '{name}'. Known providers: {known}.") from None


def resolve_key(provider: ProviderConfig, env: Mapping[str, str]) -> str | None:
    """API key for a provider from the environment; local providers need none."""
    if provider.key_env is None:
        return "ollama"
    return env.get(provider.key_env) or None


class ModelRoute(BaseModel):
    """One link in a role's fallback chain, written as ``provider:model``."""

    provider: str
    model: str

    @classmethod
    def parse(cls, spec: str) -> ModelRoute:
        provider, sep, model = spec.partition(":")
        if not sep or not provider or not model:
            raise ConfigError(f"'{spec}' is not provider:model, e.g. nim:nvidia/some-model.")
        get_provider(provider)
        return cls(provider=provider, model=model)

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"
