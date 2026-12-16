"""ProviderService: provider status, model discovery and role routes (ADR-005)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, SentinelError
from sentinel.llm.client import LLMClient, OpenAICompatClient
from sentinel.llm.providers import PROVIDERS, ModelRoute, get_provider, resolve_key
from sentinel.llm.router import PROBE_EVERY, FallbackHook, RouteHealth, Router
from sentinel.llm.stats import ModelStats
from sentinel.workspace.keys import KeyStore, MemoryKeyStore
from sentinel.workspace.settings import ROLES, SettingsStore


class ModelRank(BaseModel):
    """One model in `sentinel models rank`: its skill tier, roles and measured speed."""

    route: str
    tier: int | None = None
    roles: list[str]
    p50: float | None = None  # seconds to the first token, usual
    p90: float | None = None  # seconds to the first token, slow end
    samples: int = 0
    fail_rate: float = 0.0


class ProviderStatus(BaseModel):
    name: str
    label: str
    base_url: str
    key_env: str | None
    configured: bool
    key_source: str = ""  # "keyring", "environment", "not needed" or ""


ClientFactory = Callable[[ModelRoute, bool], LLMClient]

# A route with backups after it gives up quickly, so a dead primary does not hang the
# chat; the last route of a chain waits longer and retries.
FIRST_TIMEOUT = 60.0  # a silent route is hedged after a few seconds anyway (router)
LAST_TIMEOUT = 90.0


class ProviderService:
    def __init__(self, home: Path, env: Mapping[str, str], keys: KeyStore | None = None) -> None:
        self._settings = SettingsStore(home)
        self._keys: KeyStore = keys or MemoryKeyStore()
        self._from_env = dict(env)
        self._env: dict[str, str] = {}
        # One view of which models are down, for every router of this process (ADR-021).
        self.health = RouteHealth(
            probe_every=PROBE_EVERY, stats=ModelStats(home / "model-stats.json")
        )
        self._reload()

    def _reload(self) -> None:
        """Keyring first, then the environment variable (so `setx` keeps working)."""
        merged = dict(self._from_env)
        for p in PROVIDERS.values():
            if p.key_env and (k := self._keys.get(p.name)):
                merged[p.key_env] = k
        self._env = merged

    def _source(self, name: str) -> str:
        p = get_provider(name)
        if p.key_env is None:
            return "not needed"
        if self._keys.get(name):
            return "keyring"
        return "environment" if self._from_env.get(p.key_env) else ""

    def set_key(self, provider: str, value: str) -> None:
        p = get_provider(provider)
        if p.key_env is None:
            raise ConfigError(f"{p.label} runs locally and needs no key.")
        value = value.strip()
        if not value:
            raise ConfigError("The key is empty.")
        self._keys.set(p.name, value)
        self._reload()

    def remove_key(self, provider: str) -> bool:
        removed = self._keys.delete(get_provider(provider).name)
        self._reload()
        return removed

    def status(self) -> list[ProviderStatus]:
        return [
            ProviderStatus(
                name=p.name,
                label=p.label,
                base_url=p.base_url,
                key_env=p.key_env,
                configured=resolve_key(p, self._env) is not None,
                key_source=self._source(p.name),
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

    def set_routes(self, role: str, specs: list[str], *, add: bool = False) -> list[str]:
        """Replace the role's models (or, with ``add``, append to them; repeats dropped)."""
        if role not in ROLES:
            raise ConfigError(f"Unknown role '{role}'. Roles: {', '.join(ROLES)}.")
        settings = self._settings.load()
        before = settings.roles.get(role, []) if add else []
        routes: list[str] = []
        for spec in [*before, *specs]:
            route = str(ModelRoute.parse(spec))
            if route not in routes:
                routes.append(route)
        settings.roles[role] = routes
        self._settings.save(settings)
        return routes

    def router(
        self,
        role: str,
        *,
        factory: ClientFactory | None = None,
        on_fallback: FallbackHook | None = None,
        on_backup: FallbackHook | None = None,
    ) -> Router:
        routes = self.routes()
        specs = routes.get(role) or routes.get("actor") or []
        if not specs:
            raise ConfigError(
                "No model is set up yet. Pick one with, for example:\n"
                "  sentinel models list nim\n"
                "  sentinel models use actor nim:<model-id>"
            )
        make = factory or self._client
        usable: list[ModelRoute] = []
        for spec in self.chain(role, specs):
            route = ModelRoute.parse(spec)
            if factory is None and resolve_key(get_provider(route.provider), self._env) is None:
                continue  # an unconfigured provider is skipped in a chain (ADR-005)
            usable.append(route)
        chain: list[tuple[str, LLMClient]] = [
            (str(route), make(route, i == len(usable) - 1)) for i, route in enumerate(usable)
        ]
        if not chain:
            keys = ", ".join(
                p.key_env
                for p in (get_provider(ModelRoute.parse(s).provider) for s in specs)
                if p.key_env
            )
            raise ConfigError(f"No API key found for the configured models. Set: {keys}.")
        tiers = self._settings.load().tiers
        return Router(
            chain,
            on_fallback=on_fallback,
            on_backup=on_backup,
            health=self.health,
            tier=tiers.get,
        )

    def chain(self, role: str, specs: list[str] | None = None) -> list[str]:
        """The role's own models, then the backups: the `backup` role and the other
        roles' models. Backups as good as the primary (by skill tier) come first, the
        faster first; weaker ones are a last resort. Without tiers, models of the
        primary's provider come first, so one NIM key keeps working (ADR-021)."""
        routes = self.routes()
        own = specs if specs is not None else (routes.get(role) or routes.get("actor") or [])
        extra = [*routes.get("backup", []), *(s for r in ROLES if r != role for s in routes[r])]
        first = own[0].split(":", 1)[0] if own else ""
        tiers = self._settings.load().tiers
        top = tiers.get(own[0]) if own else None

        def key(spec: str) -> tuple[int, int, int, float]:
            tier = tiers.get(spec)
            # equal or better first; not rated next; weaker last
            group = 1 if tier is None or top is None else 0 if tier <= top else 2
            same = 0 if spec.split(":", 1)[0] == first else 1
            p50 = self.health.stats.speed(spec).percentile(0.5)
            return (group, tier if tier is not None else 99, same, p50 if p50 is not None else 0)

        backups = sorted(dict.fromkeys(extra), key=key)
        out: list[str] = []
        for spec in [*own, *backups]:
            if spec not in out:
                out.append(spec)
        return out

    def set_tier(self, spec: str, tier: int) -> str:
        """Rate a model's skill: 1 = best. 0 removes the rating."""
        route = str(ModelRoute.parse(spec))
        if tier < 0 or tier > 9:
            raise ConfigError("Use a tier from 1 (best) to 9, or 0 to remove it.")
        settings = self._settings.load()
        if tier:
            settings.tiers[route] = tier
        else:
            settings.tiers.pop(route, None)
        self._settings.save(settings)
        return route

    def rank(self) -> list[ModelRank]:
        """Every configured or rated model, best tier first, with its measured speed."""
        routes = self.routes()
        tiers = self._settings.load().tiers
        names = list(dict.fromkeys([*(s for r in ROLES for s in routes[r]), *tiers]))
        out: list[ModelRank] = []
        for spec in names:
            speed = self.health.stats.speed(spec)
            out.append(
                ModelRank(
                    route=spec,
                    tier=tiers.get(spec),
                    roles=[r for r in ROLES if spec in routes[r]],
                    p50=speed.percentile(0.5),
                    p90=speed.percentile(0.9),
                    samples=len(speed.seconds),
                    fail_rate=speed.fail_rate,
                )
            )
        return sorted(out, key=lambda m: (m.tier or 99, m.p50 if m.p50 is not None else 99))

    def secrets(self) -> list[str]:
        """Configured key values, so they can be redacted everywhere."""
        return [k for p in PROVIDERS.values() if p.key_env and (k := self._env.get(p.key_env))]

    def _client(self, route: ModelRoute, last: bool = True) -> OpenAICompatClient:
        provider = get_provider(route.provider)
        key = resolve_key(provider, self._env)
        if key is None:
            raise ConfigError(f"Set {provider.key_env} to use {provider.label}.")
        return OpenAICompatClient(
            provider=provider.name,
            base_url=provider.base_url,
            api_key=key,
            model=route.model,
            timeout=LAST_TIMEOUT if last else FIRST_TIMEOUT,
            max_retries=1 if last else 0,
        )
