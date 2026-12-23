"""Android tools: install, launch, read the screen, tap, type, keys, swipe."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator
from pydantic.json_schema import SkipJsonSchema

from sentinel.adapters.android.adb import AdbClient, AdbError, ScreenState, UiElement
from sentinel.policy.engine import Permission
from sentinel.policy.risk import assess
from sentinel.tools.common import ScreenTracker
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.locators import LocatorStore, best, clean, find, heal_note, used_line
from sentinel.workspace.profiles import Target


def _must_say(schema: dict[str, Any]) -> None:
    """The model must give these; they have defaults only for older recorded steps."""
    schema["required"] = [*schema.get("required", []), "label", "why"]


class AppArgs(BaseModel):
    app: str = Field(
        default="",
        description="Name of the Android target in the project (blank = the first one).",
    )


class AimedArgs(BaseModel):
    """A touch needs a reason and a named element: never a random or trial one. A replay
    of recorded steps (``at`` is set) finds its element by the saved locators instead."""

    model_config = ConfigDict(json_schema_extra=_must_say)

    element: str = Field(description="Element ID from the latest screen, e.g. a3.")
    label: str = Field(
        default="",
        description="That element's words exactly as listed on the latest screen, e.g. LOG IN. "
        "For one listed without words: unnamed.",
    )
    why: str = Field(
        default="",
        description="Which step of the task this is for, and what you expect to happen.",
    )

    @model_validator(mode="after")
    def _aimed(self) -> Self:
        if getattr(self, "at", None) is None and not (self.label.strip() and self.why.strip()):
            raise ValueError(
                "say the element's name as listed on the screen and why the task needs this; "
                "never touch something just to see what happens"
            )
        return self


class TapArgs(AimedArgs):
    pass


class TypeArgs(AimedArgs):
    text: str = Field(description="Text to type. Use only test data.")


class KeyArgs(BaseModel):
    key: str = Field(description="back, home, enter, tab, delete or recent.")


class SwipeArgs(BaseModel):
    direction: str = Field(description="up (scroll down the page) or down.")


UNNAMED_TAP = "Tap an unnamed control"


class NoArgs(BaseModel):
    pass


def package_of(target: Target) -> str:
    return target.url.removeprefix("android://").strip("/")


def android_tools(
    adb: AdbClient,
    targets: list[Target],
    knowledge: KnowledgeStore,
    screen: ScreenTracker,
    *,
    settle: Callable[[], None] = lambda: time.sleep(0.8),
    locators: LocatorStore | None = None,
    refresh: Callable[[str], str] = lambda _apk: "",
) -> list[ToolSpec]:
    apps = [t for t in targets if t.url.startswith("android://")]
    state = {"package": ""}
    adb.app = package_of(apps[0]) if len(apps) == 1 else ""

    def app(name: str) -> Target:
        for t in apps:
            if not name or t.name == name:
                return t
        names = ", ".join(t.name for t in apps) or "none"
        raise AdbError(f"No Android target '{name}' in this project (targets: {names}).")

    def here(_a: object) -> str:
        return f"android://{state['package']}" if state["package"] else "android://device"

    def target_of(a: AppArgs) -> str:
        try:
            return app(a.app).url
        except AdbError:
            return "android://unknown"

    def capture() -> tuple[str, bytes]:
        return here(None), adb.screenshot()

    def screen_output(s: ScreenState, ctx: ToolContext, note: str) -> ToolOutput:
        screen.capture = capture
        if s.package:
            state["package"] = s.package
        labels = [e.describe() for e in s.elements]
        title = next((e.text for e in s.elements if e.text), s.package)
        if locators is not None:  # the locator map (ADR-030)
            locators.seen(
                f"android://{s.package}",
                [(_name(e), ui_locators(e)) for e in s.elements],
                ctx.task_id,
            )
        knowledge.record_page(
            url=f"android://{s.package}/{title[:40]}",
            title=title,
            task_id=ctx.task_id,
            elements=labels,
        )
        artifacts = [
            Artifact("screenshot", "image/png", adb.screenshot(), f"{note}: {s.package}"),
            Artifact(
                "screen_state",
                "application/json",
                s.model_dump_json(indent=2).encode(),
                f"screen state: {s.package}",
            ),
        ]
        return ToolOutput(
            observation=s.summary(), ok=not (s.crashed or s.errors), artifacts=artifacts
        )

    def after(ctx: ToolContext, note: str) -> ToolOutput:
        settle()
        return screen_output(adb.screen(), ctx, note)

    def install(a: AppArgs, _ctx: ToolContext) -> ToolOutput:
        t = app(a.app)
        if not t.apk:
            raise AdbError(f"Target '{t.name}' has no APK set (sentinel project target --apk).")
        result = adb.install(Path(t.apk))
        return ToolOutput(observation=f"Installed {Path(t.apk).name}: {result[-200:]}")

    def launch(a: AppArgs, ctx: ToolContext) -> ToolOutput:
        t = app(a.app)
        pkg = package_of(t)
        adb.device()  # starts Sentinel's own phone when that is the one in use (ADR-048)
        note = refresh(t.apk or "")
        adb.clear_logs()
        adb.launch(pkg)
        state["package"] = pkg
        out = after(ctx, f"launched {pkg}")
        if note:
            out.observation = f"{note}\n{out.observation}"
        return out

    def read(_a: NoArgs, ctx: ToolContext) -> ToolOutput:
        return screen_output(adb.screen(), ctx, "screen")

    def tap_words(a: TapArgs) -> tuple[str, str]:
        """'Tap "Save"': the element's words, so a look-only check can refuse it."""
        try:
            el = adb.element(a.element)
        except AdbError:
            return f"Tap {a.element}", ""
        where = " | ".join(t for t in (state["package"], a.why and f"Why: {a.why}") if t)
        return (f'Tap "{_label(el)}"' if _label(el) else UNNAMED_TAP), where

    def risky(a: TapArgs) -> tuple[Permission, str] | None:
        """A tap that deletes, pays or sends needs more than Execute (ADR-024)."""
        try:
            el = adb.element(a.element)
        except AdbError:
            return None  # unknown ID: the tap itself reports it
        return assess(el.text, el.desc, el.resource_id.rsplit("/", 1)[-1])

    def tap(a: TapArgs, ctx: ToolContext) -> ToolOutput:
        adb.tap(a.element)
        return after(ctx, f"tapped {a.element}")

    def type_(a: TypeArgs, ctx: ToolContext) -> ToolOutput:
        adb.type_text(a.element, a.text)
        return after(ctx, f"typed into {a.element}")

    def key(a: KeyArgs, ctx: ToolContext) -> ToolOutput:
        adb.key(a.key)
        return after(ctx, f"pressed {a.key}")

    def swipe(a: SwipeArgs, ctx: ToolContext) -> ToolOutput:
        adb.swipe(a.direction)
        return after(ctx, f"swiped {a.direction}")

    specs = [
        ToolSpec(
            "android_install",
            "Install (or update) the project's APK on the connected device or emulator.",
            AppArgs,
            Permission.EXECUTE,
            target_of,
            install,
        ),
        ToolSpec(
            "android_launch",
            "Start the app and return its screen: elements (a1, a2...), errors, screenshot.",
            AppArgs,
            Permission.EXECUTE,
            target_of,
            launch,
        ),
        ToolSpec(
            "android_screen",
            "Read the current screen without acting.",
            NoArgs,
            Permission.READ,
            here,
            read,
        ),
        ToolSpec(
            "android_tap",
            "Tap one element the task needs, by its ID and name from the latest screen, with "
            "the reason. One tap at a time: the IDs change after each.",
            TapArgs,
            Permission.EXECUTE,
            here,
            tap,
            risk=risky,
            describe=tap_words,
        ),
        ToolSpec(
            "android_type",
            "Tap a text field and type into it.",
            TypeArgs,
            Permission.EXECUTE,
            here,
            type_,
        ),
        ToolSpec(
            "android_key",
            "Press a device key: back, home, enter, tab, delete, recent.",
            KeyArgs,
            Permission.EXECUTE,
            here,
            key,
        ),
        ToolSpec(
            "android_swipe",
            "Swipe the screen up or down to scroll.",
            SwipeArgs,
            Permission.EXECUTE,
            here,
            swipe,
        ),
    ]
    return [_with_locators(spec, adb, locators) for spec in specs]


def _label(e: UiElement) -> str:
    return e.text or e.desc or e.resource_id.rsplit("/", 1)[-1]


def _check_aim(adb: AdbClient, a: AimedArgs) -> None:
    """The ID must still be the element that was meant: IDs change with every screen."""
    label = " ".join(_label(adb.element(a.element)).lower().split())
    name = " ".join(a.label.lower().split())
    if not label:
        same = name in ("unnamed", "")
    else:  # the listing cuts long texts, so the start is enough
        same = name == label or (len(name) >= 20 and label.startswith(name.rstrip(". ")))
    if not same:
        raise AdbError(
            f"Not touched: {a.element} is now '{label or 'unnamed'}', not '{a.label}'. Read the "
            "screen again and pick the element the task needs."
        )


AtMap = dict[str, dict[str, str]]


def ui_locators(e: UiElement) -> dict[str, str]:
    """resource-id, content-desc, text, then class + label (ADR-030)."""
    rid = e.resource_id.rsplit("/", 1)[-1] if e.resource_id else ""
    label = e.text or e.desc or rid
    return clean(
        {
            "testid": rid,
            "desc": e.desc,
            "text": e.text,
            "role": f"{e.cls.rsplit('.', 1)[-1]}:{label}" if label else "",
        }
    )


def _name(e: UiElement) -> str:
    return f"{e.cls.rsplit('.', 1)[-1]} '{(e.text or e.desc or e.resource_id)[:60]}'"


def _with_locators(spec: ToolSpec, adb: AdbClient, store: LocatorStore | None) -> ToolSpec:
    """Taps and typing: save the element's locators; a replay finds it again by them
    and reports a healed step (the browser tools do the same)."""
    if "element" not in spec.input_model.model_fields:
        return spec
    model = create_model(
        spec.input_model.__name__,
        __base__=spec.input_model,
        at=(SkipJsonSchema[AtMap | None], None),
    )
    inner = spec.handler

    def handler(a: Any, ctx: ToolContext) -> ToolOutput:
        page = f"android://{adb.last_package}"
        notes: list[str] = []
        at: AtMap = getattr(a, "at", None) or {}
        saved = at.get("element")
        if saved:
            elements = adb.elements()
            hit = find(saved, [ui_locators(e) for e in elements])
            if hit is None:
                raise AdbError(
                    "Could not find the element again: none of its locators matches this "
                    f"screen (best was {best(saved)})."
                )
            a = a.model_copy(update={"element": elements[hit[0]].id})
            note = heal_note(saved, hit[1])
            if note:
                notes.append(note)
                if store is not None:
                    store.healed(page, _name(elements[hit[0]]), note)
        else:
            _check_aim(adb, a)
        used: AtMap = {}
        try:
            el = adb.element(str(a.element))
        except AdbError:
            el = None
        if el is not None and (locs := ui_locators(el)):
            used["element"] = locs
            if store is not None:
                store.used(page, _name(el), locs, ctx.task_id)
        out = inner(a, ctx)
        extra = [*notes, used_line(used)] if used else notes
        if extra:
            out.observation = out.observation + "\n" + "\n".join(extra)
        return out

    return replace(spec, input_model=model, handler=handler)
