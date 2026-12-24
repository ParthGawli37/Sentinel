"""ProviderService: provider status, model discovery and role routes (ADR-005)."""

from __future__ import annotations

import contextlib
import re
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, ProviderError, SentinelError
from sentinel.llm.autopick import Candidate, pick, shortlist
from sentinel.llm.client import LLMClient, OpenAICompatClient
from sentinel.llm.exam import ExamResult, run_exam
from sentinel.llm.providers import PROVIDERS, ModelRoute, get_provider, resolve_key
from sentinel.llm.router import PROBE_EVERY, FallbackHook, RouteHealth, Router
from sentinel.llm.stats import ModelStats
from sentinel.workspace.catalog import CatalogStore
from sentinel.workspace.keys import KeyStore, MemoryKeyStore
from sentinel.workspace.settings import ROLES, SettingsStore


class ModelRank(BaseModel):
    """One model in `sentinel models rank`: its skill tier, roles and measured speed."""

    route: str
    tier: int | None = None
    tier_source: str = ""  # "measured", "set by you" or "" (not ranked yet)
    score: float | None = None  # skills test and real runs, 0-100
    roles: list[str]
    p50: float | None = None  # seconds to the first token, usual
    p90: float | None = None  # seconds to the first token, slow end
    samples: int = 0
    fail_rate: float = 0.0
    tokens_in: int = 0  # every request, used or not (ADR-023)
    tokens_out: int = 0
    wasted_calls: int = 0  # answers paid for but not used (stopped, or lost the race)
    wasted_tokens: int = 0
    estimated: bool = False  # some counts estimated from text length

    def usage_line(self) -> str:
        """``12.3k tokens (1.2k wasted on 3 unused answers)``, or "" before any use."""
        total = self.tokens_in + self.tokens_out
        if not total:
            return ""
        line = f"{_k(total)} tokens"
        if self.wasted_calls:
            line += f" ({_k(self.wasted_tokens)} wasted on {self.wasted_calls} unused answers)"
        return line + (" ~" if self.estimated else "")


def _k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


class ProviderStatus(BaseModel):
    name: str
    label: str
    base_url: str
    key_env: str | None
    configured: bool
    key_source: str = ""  # "keyring", "environment", "not needed" or ""


# Keys start with their provider's own mark, so one pasted in the chat is recognised.
_KEY_MARKS = {"nim": "nvapi-", "groq": "gsk_", "openrouter": "sk-or-"}
_KEY = re.compile(r"(?<![\w-])(?:nvapi-|gsk_|sk-or-)[\w-]{8,}")
KEY_HIDDEN = "[hidden API key]"
_NAMES = {"nvidia": "nim", "openrouter": "openrouter", "open router": "openrouter"}


def typed_keys(text: str) -> list[tuple[str, str]]:
    """The API keys written in a message, each with its provider."""
    found = [m.group() for m in _KEY.finditer(text)]
    return [(p, k) for k in found for p, mark in _KEY_MARKS.items() if k.startswith(mark)]


def hide_keys(text: str) -> str:
    return _KEY.sub(KEY_HIDDEN, text)


def provider_name(said: str) -> str:
    """ "NVIDIA" and "open router" as Sentinel's own provider names."""
    low = " ".join(said.lower().split())
    return _NAMES.get(low, low)


ClientFactory = Callable[[ModelRoute, bool], LLMClient]

# A route with backups after it gives up quickly, so a dead primary does not hang the
# chat; the last route of a chain waits longer and retries.
FIRST_TIMEOUT = 60.0  # a silent route is hedged after a few seconds anyway (router)
LAST_TIMEOUT = 90.0
LIST_TIMEOUT = 10.0  # asking a provider for its models at launch
TEST_TIMEOUT = 30.0  # one question of the skills test
QUICK_PATIENCE = 4.0  # a quick reply is asked from the next model too after this long
LIST_AGAIN = timedelta(days=1)  # new models appear, old ones go
TEST_AGAIN = timedelta(days=7)
ASK_AGAIN = timedelta(days=1)  # a model that did not answer its test
TEMPERATURE = 0.2
CHAT_TEMPERATURE = 0.7  # talking needs some life; the agent stays careful (ADR-041)


def _older(stamp: str, than: timedelta) -> bool:
    try:
        return datetime.now(UTC) - datetime.fromisoformat(stamp) > than
    except (ValueError, TypeError):
        return True


_STATS: dict[Path, ModelStats] = {}


def _shared_stats(path: Path) -> ModelStats:
    """One per file: services are built again after a settings change, and a test still
    running for the old ones must not overwrite what the new ones measure."""
    path = path.resolve()
    if path not in _STATS:
        _STATS[path] = ModelStats(path)
    return _STATS[path]


class ProviderService:
    def __init__(self, home: Path, env: Mapping[str, str], keys: KeyStore | None = None) -> None:
        self._settings = SettingsStore(home)
        self._catalog = CatalogStore(home)
        self._keys: KeyStore = keys or MemoryKeyStore()
        self._from_env = dict(env)
        self._env: dict[str, str] = {}
        # One view of which models are down, for every router of this process (ADR-021).
        self.health = RouteHealth(
            probe_every=PROBE_EVERY, stats=_shared_stats(home / "model-stats.json")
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
        route = ModelRoute(provider=provider, model="-")
        return self._client(route, timeout=LIST_TIMEOUT).list_models()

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
        """The models of each role: set by hand, else picked by Sentinel, else (nothing
        found yet) the ones saved before it picked them itself."""
        saved = self._settings.load()
        picks = self._catalog.load().picks
        return {
            role: saved.roles.get(role, [])
            if role in saved.by_hand
            else picks.get(role) or saved.roles.get(role, [])
            for role in ROLES
        }

    def by_hand(self) -> list[str]:
        return self._settings.load().by_hand

    # -- choosing the models itself (ADR-054) ------------------------------------------
    def discover(
        self, *, force: bool = False, lister: Callable[[str], list[str]] | None = None
    ) -> bool:
        """Ask the providers with a key what they offer, keep the few models worth testing
        and pick one for each kind of work. Asked at most once a day, or when a provider
        with a key is new. False when there is nothing to pick from."""
        list_fn = lister or self.list_models
        catalog = self._catalog.load()
        names = self._automatic()
        old = catalog.found
        ask = [n for n in names if force or n not in old or _older(catalog.at, LIST_AGAIN)]
        saved = [s for specs in self._settings.load().roles.values() for s in specs]

        def listed(name: str) -> list[str] | None:
            try:
                offered = list_fn(name)
            except SentinelError:
                return None  # not reachable now: what was found before still counts
            mine = [s for s in saved if s.startswith(f"{name}:") and s.split(":", 1)[1] in offered]
            if name == "openrouter":  # never spend money on a model nobody chose
                offered = [m for m in offered if m.endswith(":free")]
            return list(dict.fromkeys([*mine, *shortlist(name, offered)]))

        if ask:
            with ThreadPoolExecutor(max_workers=len(ask)) as pool:
                fresh = dict(zip(ask, pool.map(listed, ask), strict=True))
            for name, models in fresh.items():
                if models is not None:
                    catalog.found[name] = models
            if any(m is not None for m in fresh.values()):
                catalog.at = datetime.now(UTC).isoformat()
        catalog.found = {n: catalog.found[n] for n in names if n in catalog.found}
        self._catalog.save(catalog)
        self.pick_models()
        return bool(self.routes()["actor"])

    def prepare(self) -> bool:
        """The quick part of a launch: find the models when there are none yet or the keys
        changed, else pick again from how they did since. False: nothing to pick from."""
        if set(self._automatic()) != set(self._catalog.load().found):
            return self.discover()
        if self._found():
            self.pick_models()
        return bool(self.routes()["actor"])

    def pick_models(self) -> dict[str, list[str]]:
        """Pick again from what is known by now about the models found."""
        found = [self._candidate(s) for s in self._found()]
        picks = pick(found, self._settings.load().roles)
        catalog = self._catalog.load()
        catalog.picks = picks
        self._catalog.save(catalog)
        return picks

    def pick_for_me(self) -> None:
        """Forget what was set by hand: Sentinel picks every model again."""
        settings = self._settings.load()
        settings.by_hand = []
        self._settings.save(settings)

    def tune(self) -> None:
        """Test the models found but not tested lately, then pick again. Slow: meant for
        the background. Nothing changes until every one of them is tested."""
        lock = self.health.stats.testing
        if not lock.acquire(blocking=False):
            return  # a test is running already
        try:
            if todo := self.untested():
                self.test_models(todo)
            if self._found():
                self.pick_models()
        finally:
            lock.release()

    def _automatic(self) -> list[str]:
        """Providers whose models are picked without asking: those with a key. OpenRouter
        only when it is the only key, since it bills each model and its free ones may keep
        what they are sent."""
        ready = [p.name for p in PROVIDERS.values() if not p.local and resolve_key(p, self._env)]
        return [n for n in ready if n != "openrouter"] or ready

    def _found(self) -> list[str]:
        """The models found, and the saved ones of the other providers with a key."""
        specs = [s for models in self._catalog.load().found.values() for s in models]
        if not specs:
            return []
        automatic = self._automatic()
        for spec in (s for r in self._settings.load().roles.values() for s in r):
            provider = get_provider(spec.split(":", 1)[0])
            known = provider.name in automatic or provider.local
            if not known and resolve_key(provider, self._env):
                specs.append(spec)
        return list(dict.fromkeys(specs))

    def _candidate(self, spec: str) -> Candidate:
        s = self.health.stats.speed(spec)
        return Candidate(
            spec=spec,
            tier=self.tier(spec),
            seconds=s.pace(),
            fail_rate=s.fail_rate,
            calls=s.ok + s.failed,
        )

    def set_routes(self, role: str, specs: list[str], *, add: bool = False) -> list[str]:
        """Replace the role's models by hand (or, with ``add``, append to them; repeats
        dropped). With no models, Sentinel picks them again."""
        if role not in ROLES:
            raise ConfigError(f"Unknown role '{role}'. Roles: {', '.join(ROLES)}.")
        settings = self._settings.load()
        before = self.routes()[role] if add else []
        routes: list[str] = []
        for spec in [*before, *specs]:
            route = str(ModelRoute.parse(spec))
            if route not in routes:
                routes.append(route)
        settings.roles[role] = routes
        settings.by_hand = [r for r in settings.by_hand if r != role] + ([role] if routes else [])
        self._settings.save(settings)
        return routes

    def router(
        self,
        role: str,
        *,
        factory: ClientFactory | None = None,
        on_fallback: FallbackHook | None = None,
        on_backup: FallbackHook | None = None,
        lively: bool | None = None,
    ) -> Router:
        """The models for a role. ``chat`` is the fast one: the first good answer wins.
        ``lively``: worded with some life; by default only when chatting."""
        quick = role == "chat"
        specs = self._own(role, self.routes())
        if not specs and factory is None and self._automatic():
            self.discover()  # a first run that did not pass the start screen
            specs = self._own(role, self.routes())
        if not specs:
            raise ConfigError(
                "No model is set up yet. Pick one with, for example:\n"
                "  sentinel models list nim\n"
                "  sentinel models use actor nim:<model-id>"
            )
        make = factory or partial(
            self._client,
            temperature=CHAT_TEMPERATURE if (quick if lively is None else lively) else TEMPERATURE,
        )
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
        return Router(
            chain,
            on_fallback=on_fallback,
            on_backup=on_backup,
            health=self.health,
            tier=None if quick else self.tier,
            patience=QUICK_PATIENCE if quick else None,
        )

    @staticmethod
    def _own(role: str, routes: dict[str, list[str]]) -> list[str]:
        """A role's own models; the chat falls back to the planner's, others to the
        actor's (ADR-040)."""
        fallback = ("planner", "actor") if role == "chat" else ("actor",)
        for name in (role, *fallback):
            if routes.get(name):
                return routes[name]
        return []

    def chain(self, role: str, specs: list[str] | None = None) -> list[str]:
        """The role's own models, then the backups: the `backup` role and the other
        roles' models. Backups as good as the primary (by skill tier) come first, the
        faster first; weaker ones are a last resort. Without tiers, models of the
        primary's provider come first, so one NIM key keeps working (ADR-021). For quick
        replies the quickest good one comes first instead (ADR-054)."""
        routes = self.routes()
        own = specs if specs is not None else self._own(role, routes)
        extra = [*routes.get("backup", []), *(s for r in ROLES if r != role for s in routes[r])]
        first = own[0].split(":", 1)[0] if own else ""
        top = self.tier(own[0]) if own else None

        def key(spec: str) -> tuple[int, int, int, float]:
            tier = self.tier(spec)
            # equal or better first; not rated next; weaker last
            group = 1 if tier is None or top is None else 0 if tier <= top else 2
            same = 0 if spec.split(":", 1)[0] == first else 1
            p50 = self.health.stats.speed(spec).percentile(0.5)
            return (group, tier if tier is not None else 99, same, p50 if p50 is not None else 0)

        def quick(spec: str) -> tuple[int, float]:
            c = self._candidate(spec)
            return c.standing, c.seconds if c.seconds is not None else 0.0

        if role == "chat" and all(self._candidate(s).seconds is not None for s in extra):
            backups = sorted(dict.fromkeys(extra), key=quick)
        else:
            backups = sorted(dict.fromkeys(extra), key=key)
        out: list[str] = []
        for spec in [*own, *backups]:
            if spec not in out:
                out.append(spec)
        return out

    def tier(self, spec: str) -> int | None:
        """A model's skill tier (1 = best): yours if you set one, else measured from its
        skills test and real runs, else None."""
        manual = self._settings.load().tiers.get(spec)
        return manual if manual is not None else self.health.stats.speed(spec).tier()

    def untested(self) -> list[str]:
        """Models in use or found, with a key, that have not taken the skills test yet or
        not for a week. One that did not answer it is left alone for a day."""
        routes = self.routes()
        silent = self._catalog.load().silent
        out: list[str] = []
        for spec in dict.fromkeys([*(s for r in ROLES for s in routes[r]), *self._found()]):
            provider = get_provider(ModelRoute.parse(spec).provider)
            s = self.health.stats.speed(spec)
            due = s.exam is None or s.exam_seconds is None or _older(s.exam_at, TEST_AGAIN)
            asked = spec in silent and not _older(silent[spec], ASK_AGAIN)
            if due and not asked and resolve_key(provider, self._env):
                out.append(spec)
        return out

    def test_models(
        self, specs: list[str] | None = None, *, factory: ClientFactory | None = None
    ) -> list[ExamResult]:
        """Give each model the skills test (default: every configured one) and keep the
        scores; tiers follow from them (ADR-021)."""
        routes = self.routes()
        wanted = specs or list(dict.fromkeys(s for r in ROLES for s in routes[r]))
        if not wanted:
            raise ConfigError("No models set up yet. Add some with `sentinel models use`.")
        make = factory or partial(self._client, timeout=TEST_TIMEOUT)
        results: list[ExamResult] = []
        for spec in wanted:
            route = ModelRoute.parse(spec)
            result = run_exam(str(route), make(route, True))
            if result.answered:  # a model that could not be reached at all keeps no score
                when = datetime.now(UTC).isoformat()
                self.health.stats.record_exam(str(route), result.score, when, result.seconds)
            self._note_silent(str(route), silent=not result.answered)
            results.append(result)
        return results

    def test_in_background(self) -> list[str]:
        """The slow part of a launch: look for new models once a day and test what was not
        tested lately. The names of the models that are tested for sure."""
        todo = self.untested()
        catalog = self._catalog.load()
        stale = bool(catalog.found) and _older(catalog.at, LIST_AGAIN)
        if todo or stale:

            def work() -> None:
                with contextlib.suppress(SentinelError):
                    if stale:
                        self.discover()
                    self.tune()

            threading.Thread(target=work, daemon=True).start()
        return todo

    def _note_silent(self, spec: str, *, silent: bool) -> None:
        catalog = self._catalog.load()
        if not catalog.found:
            return  # the models are not picked automatically here
        if silent:
            catalog.silent[spec] = datetime.now(UTC).isoformat()
        elif catalog.silent.pop(spec, None) is None:
            return
        self._catalog.save(catalog)

    def set_tier(self, spec: str, tier: int) -> str:
        """Set a model's tier by hand (1 = best), overriding the measured one. 0 goes back
        to the measured tier."""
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
            manual = tiers.get(spec)
            measured = speed.tier()
            out.append(
                ModelRank(
                    route=spec,
                    tier=manual if manual is not None else measured,
                    tier_source="set by you"
                    if manual is not None
                    else ("measured" if measured is not None else ""),
                    score=speed.score(),
                    roles=[r for r in ROLES if spec in routes[r]],
                    p50=speed.percentile(0.5),
                    p90=speed.percentile(0.9),
                    samples=len(speed.seconds),
                    fail_rate=speed.fail_rate,
                    tokens_in=speed.tokens_in,
                    tokens_out=speed.tokens_out,
                    wasted_calls=speed.wasted_calls,
                    wasted_tokens=speed.wasted_in + speed.wasted_out,
                    estimated=speed.estimated,
                )
            )
        return sorted(
            out,
            key=lambda m: (m.tier or 99, -(m.score or 0), m.p50 if m.p50 is not None else 99),
        )

    def secrets(self) -> list[str]:
        """Configured key values, so they can be redacted everywhere."""
        return [k for p in PROVIDERS.values() if p.key_env and (k := self._env.get(p.key_env))]

    def web_search(self, question: str) -> str:
        """Search the web with the first saved provider that has its own search
        (ADR-042), largest model first."""
        problem = ""
        for provider in PROVIDERS.values():
            if not provider.search_tool or resolve_key(provider, self._env) is None:
                continue
            fitting = [
                m for m in self.list_models(provider.name) if re.search(provider.search_models, m)
            ]
            fitting.sort(key=lambda m: int(re.findall(r"\d+", m)[-1]), reverse=True)
            for model in fitting:
                route = ModelRoute(provider=provider.name, model=model)
                try:
                    return self._client(route).web_search(question, provider.search_tool)
                except ProviderError as exc:
                    problem = str(exc)
        raise ProviderError(problem or "web search needs a Groq key, and none is saved")

    def client(self, spec: str) -> OpenAICompatClient:
        """One model's client with its saved key (diagnostics, e.g. the stream-stop check)."""
        return self._client(ModelRoute.parse(spec))

    def _client(
        self,
        route: ModelRoute,
        last: bool = True,
        temperature: float = TEMPERATURE,
        timeout: float | None = None,
    ) -> OpenAICompatClient:
        provider = get_provider(route.provider)
        key = resolve_key(provider, self._env)
        if key is None:
            raise ConfigError(f"Set {provider.key_env} to use {provider.label}.")
        return OpenAICompatClient(
            provider=provider.name,
            base_url=provider.base_url,
            api_key=key,
            model=route.model,
            timeout=timeout or (LAST_TIMEOUT if last else FIRST_TIMEOUT),
            max_retries=1 if last and timeout is None else 0,
            temperature=temperature,
        )
