"""ProviderService: provider status, model discovery and role routes (ADR-005)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, SentinelError
from sentinel.llm.client import LLMClient, OpenAICompatClient
from sentinel.llm.providers import PROVIDERS, ModelRoute, get_provider, resolve_key
from sentinel.llm.router import FallbackHook, Router
from sentinel.workspace.settings import ROLES, SettingsStore


class ProviderStatus(BaseModel):
    name: str
    label: str
    base_url: str
    key_env: str | None
    configured: bool


ClientFactory = Callable[[ModelRoute], LLMClient]


class ProviderService:
    def __init__(self, home: Path, env: Mapping[str, str]) -> None:
        self._settings = SettingsStore(home)
        self._env = env

    def status(self) -> list[ProviderStatus]:
        return [
            ProviderStatus(
                name=p.name,
                label=p.label,
                base_url=p.base_url,
                key_env=p.key_env,
                configured=resolve_key(p, self._env) is not None,
            )
            for p in PROVIDERS.values()
        ]

    def list_models(self, provider: str) -> list[str]:
        return self._client(ModelRoute(provider=provider, model="-")).list_models()

    def unknown_models(
        self, specs: list[str], *, lister: Callable[[str], list[str]] | None = None
    ) -> list[str]:
        """Routes whose model the provider does not list. Best effort: a provider that
        has no key or cannot be reached is skipped, so this never blocks `models use`."""
        list_fn = lister or self.list_models
        known: dict[str, list[str] | None] = {}
        unknown: list[str] = []
        for spec in specs:
            route = ModelRoute.parse(spec)
            if route.provider not in known:
                provider = get_provider(route.provider)
                if lister is None and provider.key_env and resolve_key(provider, self._env) is None:
                    known[route.provider] = None
                else:
                    try:
                        known[route.provider] = list_fn(route.provider)
                    except SentinelError:
                        known[route.provider] = None
            models = known[route.provider]
            if models is not None and route.model not in models:
                unknown.append(str(route))
        return unknown

    def routes(self) -> dict[str, list[str]]:
        roles = self._settings.load().roles
        return {role: roles.get(role, []) for role in ROLES}

    def set_routes(self, role: str, specs: list[str]) -> list[str]:
        if role not in ROLES:
            raise ConfigError(f"Unknown role '{role}'. Roles: {', '.join(ROLES)}.")
        routes = [str(ModelRoute.parse(s)) for s in specs]
        settings = self._settings.load()
        settings.roles[role] = routes
        self._settings.save(settings)
        return routes

    def router(
        self,
        role: str,
        *,
        factory: ClientFactory | None = None,
        on_fallback: FallbackHook | None = None,
    ) -> Router:
        specs = self.routes().get(role) or self.routes().get("actor") or []
        if not specs:
            raise ConfigError(
                "No model is set up yet. Pick one with, for example:\n"
                "  sentinel models list nim\n"
                "  sentinel models use actor nim:<model-id>"
            )
        make = factory or self._client
        chain: list[tuple[str, LLMClient]] = []
        for spec in specs:
            route = ModelRoute.parse(spec)
            if factory is None and resolve_key(get_provider(route.provider), self._env) is None:
                continue  # an unconfigured provider is skipped in a chain (ADR-005)
            chain.append((str(route), make(route)))
        if not chain:
            keys = ", ".join(
                p.key_env
                for p in (get_provider(ModelRoute.parse(s).provider) for s in specs)
                if p.key_env
            )
            raise ConfigError(f"No API key found for the configured models. Set: {keys}.")
        return Router(chain, on_fallback=on_fallback)

    def secrets(self) -> list[str]:
        """Configured key values, so they can be redacted everywhere."""
        return [k for p in PROVIDERS.values() if p.key_env and (k := self._env.get(p.key_env))]

    def _client(self, route: ModelRoute) -> OpenAICompatClient:
        provider = get_provider(route.provider)
        key = resolve_key(provider, self._env)
        if key is None:
            raise ConfigError(f"Set {provider.key_env} to use {provider.label}.")
        return OpenAICompatClient(
            provider=provider.name, base_url=provider.base_url, api_key=key, model=route.model
        )
