"""Browser, finding and memory tools for web testing."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, HttpUrl, create_model, field_validator
from pydantic.json_schema import SkipJsonSchema

from sentinel.adapters.browser.playwright_adapter import (
    BrowserSession,
    Element,
    PageState,
    StalePageError,
    UnknownElementError,
)
from sentinel.policy.engine import Permission
from sentinel.policy.risk import assess, assess_click, assess_url
from sentinel.tools.common import ScreenTracker
from sentinel.tools.contract import Artifact, ToolContext, ToolOutput, ToolSpec
from sentinel.tools.intent import UNNAMED, Aimed, Reasoned, changed, names
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.locators import (
    LocatorStore,
    best,
    clean,
    find,
    heal_note,
    used_line,
)
from sentinel.workspace.logins import SiteLogin


class OpenArgs(BaseModel):
    url: HttpUrl = Field(description="Absolute URL to open in the browser.")


class ElementArgs(Aimed):
    element: str = Field(description="Element ID from the last page state, e.g. e4.")


class FillArgs(Aimed):
    element: str = Field(description="Element ID of an input, e.g. e2.")
    text: str = Field(description="Text to type. Use only test data, never real personal data.")


class KeyArgs(Reasoned):
    key: str = Field(description="Key to press, e.g. Enter or Tab.")


class NoArgs(BaseModel):
    pass


class SelectArgs(Aimed):
    element: str = Field(description="Element ID of a <select> dropdown.")
    option: str = Field(description="The option's visible label (or its value).")


class DragArgs(Aimed):
    element: str = Field(description="Element ID to drag.")
    target: str | None = Field(default=None, description="Element ID to drop onto.")
    dx: int = Field(default=0, description="Without a target: pixels to move right (- left).")
    dy: int = Field(default=0, description="Without a target: pixels to move down (- up).")


class ScrollArgs(BaseModel):
    element: str | None = Field(default=None, description="Element ID to scroll into view.")
    dy: int = Field(
        default=600, description="Without an element: pixels to scroll down (negative: up)."
    )

    @field_validator("element", mode="before")
    @classmethod
    def _no_element(cls, value: object) -> object:
        """Models write "none" for no element."""
        said = str(value).strip().lower() if isinstance(value, str) else value
        return None if said in ("", "none", "null", "page") else value


class UploadArgs(Aimed):
    element: str = Field(description="Element ID of a file input.")
    files: list[str] = Field(description="File names from the project's uploads folder.")


class LoginArgs(BaseModel):
    username_element: str = Field(description="Element ID of the user name / email / phone box.")
    password_element: str = Field(description="Element ID of the password box.")
    submit_element: str | None = Field(
        default=None, description="Element ID of the log-in button to click afterwards."
    )
    role_element: str | None = Field(
        default=None,
        description="Element ID of the role dropdown, when the login form asks for a role. "
        "Sentinel picks the saved role.",
    )


class RightClickArgs(Aimed):
    element: str | None = Field(
        default=None, description="Element ID to right-click; none: the middle of the page."
    )


class WindowArgs(BaseModel):
    action: Literal["switch", "close"] = Field(
        description="switch: look at another open window; close: close the one on screen."
    )
    window: int = Field(default=1, description="For switch: the window's number (1, 2...).")


class DialogArgs(BaseModel):
    action: Literal["accept", "dismiss"] = Field(
        description="What to do with alert, confirm and prompt dialogs from now on."
    )
    prompt_text: str = Field(default="", description="Text to enter in prompt dialogs.")


def browser_tools(
    session: BrowserSession,
    knowledge: KnowledgeStore,
    screen: ScreenTracker,
    uploads: Path | None = None,
    login: Callable[[], SiteLogin | None] | None = None,
    locators: LocatorStore | None = None,
    paced: bool = False,
) -> list[ToolSpec]:
    """``login`` returns the project's saved test login (or None): ``browser_login``
    types it without the model ever seeing the password. ``paced`` ("guide me",
    ADR-034) adds ``wait_for_person``: the person does each step, Sentinel watches."""

    def risky_element(element_id: str) -> tuple[Permission, str] | None:
        """A click that deletes, pays or sends needs more than Execute (ADR-024). Judged
        from what the model saw and from the live element (classes, icons, the dialog
        it confirms), so an icon-only or relabelled button is caught too."""
        state = session.last_state
        el = state.element(element_id) if state is not None else None
        if el is None:
            return None  # unknown ID: the click refuses it
        words, dialog = session.element_words(element_id)
        found = assess_click(el.label, [el.hint, el.href.split("?", 1)[0], *words], dialog)
        asked = session.confirm_text(element_id)
        if found is None and asked and (found := assess(asked)) is not None:
            # Last time this button raised a browser confirm ("Delete all history?") that
            # was dismissed: now a person decides (ADR-028).
            found = (found[0], f"{found[1]}, asked in a browser confirm")
        return found

    def risky(a: ElementArgs) -> tuple[Permission, str] | None:
        return risky_element(a.element)

    def risky_select(a: SelectArgs) -> tuple[Permission, str] | None:
        """Picking "Delete selected" in an actions dropdown is a delete too. Judged by the
        option picked, not the dropdown (which lists every option)."""
        return assess(a.option)

    def risky_login(a: LoginArgs) -> tuple[Permission, str] | None:
        return risky_element(a.submit_element) if a.submit_element else None

    def allowing_risk[T](risk: tuple[Permission, str] | None, act: Callable[[], T]) -> T:
        """The pipeline only runs a risky action once it is allowed: let its own
        "Are you sure?" confirm through, and only while it runs."""
        session.risky_allowed = risk is not None
        try:
            return act()
        finally:
            session.risky_allowed = False

    def capture() -> tuple[str, bytes]:
        return session.current_url, session.screenshot()

    def page_output(state: PageState, ctx: ToolContext, note: str) -> ToolOutput:
        screen.capture = capture
        if locators is not None:  # the locator map (ADR-030): every element seen
            locators.seen(
                _path(state.url).split("?", 1)[0],
                [(element_name(e), e.loc) for e in state.elements],
                ctx.task_id,
            )
        knowledge.record_page(
            url=state.url,
            title=state.title,
            task_id=ctx.task_id,
            elements=[e.describe() for e in state.elements],
        )
        hosts = {urlsplit(c.split(" ", 2)[-1]).hostname or "" for c in state.api_calls}
        knowledge.record_api_hosts(state.url, sorted(h for h in hosts if h))
        shot = session.screenshot()
        # Page health (ADR-022): script errors, a failed page load, or a vital request
        # (document, script, API call) that got a 5xx or no answer at all.
        problems = (
            bool(state.console_errors)
            or (state.status or 200) >= 400
            or bool(state.broken_requests)
        )
        summary = state.summary()
        if session.reopened:
            session.reopened = False
            summary = (
                "Note: the browser window had been closed, so Sentinel opened it again on the "
                "last page. Read the page and carry on.\n" + summary
            )
        return ToolOutput(
            observation=summary,
            ok=not problems,
            artifacts=[
                Artifact("screenshot", "image/png", shot, f"{note}: {state.url}"),
                Artifact(
                    "page_state",
                    "application/json",
                    state.model_dump_json(indent=2).encode(),
                    f"page state: {state.url}",
                ),
            ],
        )

    def open_(a: OpenArgs, ctx: ToolContext) -> ToolOutput:
        screen.capture = capture  # also when the very first page does not open
        return page_output(session.goto(str(a.url)), ctx, "opened")

    def click(a: ElementArgs, ctx: ToolContext) -> ToolOutput:
        state = allowing_risk(risky(a), lambda: session.click(a.element))
        return page_output(state, ctx, f"clicked {a.element}")

    def fill(a: FillArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.fill(a.element, a.text), ctx, f"typed into {a.element}")

    def press(a: KeyArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.press(a.key), ctx, f"pressed {a.key}")

    def read(_a: NoArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.read(), ctx, "read")

    def dblclick(a: ElementArgs, ctx: ToolContext) -> ToolOutput:
        state = allowing_risk(risky(a), lambda: session.double_click(a.element))
        return page_output(state, ctx, f"double-clicked {a.element}")

    def right_click(a: RightClickArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.right_click(a.element), ctx, "right-clicked")

    def hover(a: ElementArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.hover(a.element), ctx, f"hovered {a.element}")

    def select(a: SelectArgs, ctx: ToolContext) -> ToolOutput:
        state = allowing_risk(risky_select(a), lambda: session.select(a.element, a.option))
        return page_output(state, ctx, f"selected in {a.element}")

    def drag(a: DragArgs, ctx: ToolContext) -> ToolOutput:
        state = session.drag(a.element, a.target, a.dx, a.dy)
        return page_output(state, ctx, f"dragged {a.element}")

    def scroll(a: ScrollArgs, ctx: ToolContext) -> ToolOutput:
        return page_output(session.scroll(a.element, a.dy), ctx, "scrolled")

    def upload(a: UploadArgs, ctx: ToolContext) -> ToolOutput:
        if uploads is None or not uploads.is_dir():
            return ToolOutput(observation="No uploads folder is set up for this project.", ok=False)
        available = sorted(f.name for f in uploads.iterdir() if f.is_file())
        chosen: list[Path] = []
        for name in a.files:
            if name not in available:  # only plain names from the folder; no paths
                return ToolOutput(
                    observation=f"'{name}' is not in the uploads folder. Available: "
                    + (", ".join(available) or "(empty)"),
                    ok=False,
                )
            chosen.append(uploads / name)
        return page_output(session.upload(a.element, chosen), ctx, f"uploaded to {a.element}")

    def dialogs(a: DialogArgs, _ctx: ToolContext) -> ToolOutput:
        session.dialog_action = a.action
        session.prompt_text = a.prompt_text
        return ToolOutput(observation=f"Dialogs will be {a.action}ed from now on.")

    def windows(a: WindowArgs, ctx: ToolContext) -> ToolOutput:
        if a.action == "close":
            return page_output(session.close_window(), ctx, "closed a window")
        return page_output(session.switch_window(a.window), ctx, f"window {a.window}")

    def log_in(a: LoginArgs, ctx: ToolContext) -> ToolOutput:
        saved = login() if login else None
        if saved is None:
            return ToolOutput(
                observation="No saved login for this project. If the page shows a demo "
                "account, type it with browser_type; otherwise finish and ask the person to "
                "type /login in the chat.",
                ok=False,
            )
        role_note = ""
        choice = saved.pick or saved.role
        if a.role_element and choice:
            try:
                session.select(a.role_element, choice)
                role_note = f', picked the role "{choice}"'
            except Exception:  # a custom dropdown: the model picks it by clicking
                role_note = (
                    f'. The role list is not a plain dropdown: open it and click "{choice}" '
                    "yourself before logging in"
                )
        session.fill(a.username_element, saved.username, shown_as="the saved user name")
        state = session.fill(a.password_element, saved.password, shown_as="the saved password")
        note = "typed the saved user name and the saved password" + role_note
        signed_in = True
        if a.submit_element:
            before = session.current_url
            session.click(a.submit_element)
            state = session.wait_for_change(before)
            signed_in = state.url != before
            note += f", then clicked {a.submit_element}"
            if state.url == before:
                note += (
                    ". Still on the same page after waiting: read the page text above for a "
                    "message. 'Wrong password' or 'unknown account' means the saved login is "
                    "wrong (finish and tell the person to check it with /login): that is not "
                    "a bug in the site, so do not record a finding for it"
                )
            else:
                note += f". Signed in: now on {state.url}"
        out = page_output(state, ctx, note)
        if signed_in and not out.ok:
            note += " (the page after login shows errors: see below; the login itself worked)"
        out.ok = signed_in  # page errors after login are findings, not a failed login
        out.observation = f"Login: {note}.\n{out.observation}"
        return out

    def here(_a: object) -> str:
        return session.current_url or "sentinel:browser"

    specs = [
        ToolSpec(
            "browser_open",
            "Open a URL in the browser. Returns title, status, errors, elements (e1, e2...) "
            "and visible text. A screenshot is saved as evidence.",
            OpenArgs,
            Permission.READ,
            lambda a: str(a.url),
            open_,
            risk=lambda a: assess_url(str(a.url)),
        ),
        ToolSpec(
            "browser_click",
            "Click one element the task needs, by its ID and words from the latest page state, "
            "with the reason.",
            ElementArgs,
            Permission.EXECUTE,
            here,
            click,
            risk=risky,
        ),
        ToolSpec(
            "browser_type",
            "Type text into an input element by its ID. For a slider (input[range]) give "
            "the value to set it to.",
            FillArgs,
            Permission.EXECUTE,
            here,
            fill,
        ),
        ToolSpec(
            "browser_press",
            "Press a keyboard key on the current page.",
            KeyArgs,
            Permission.EXECUTE,
            here,
            press,
        ),
        ToolSpec(
            "browser_double_click",
            "Double-click an element by its ID.",
            ElementArgs,
            Permission.EXECUTE,
            here,
            dblclick,
            risk=risky,
        ),
        ToolSpec(
            "browser_right_click",
            "Right-click an element (or the page) to open its context menu; its items are "
            "then listed as an open popup.",
            RightClickArgs,
            Permission.EXECUTE,
            here,
            right_click,
        ),
        ToolSpec(
            "browser_hover",
            "Move the mouse over an element (shows hover menus and tooltips).",
            ElementArgs,
            Permission.EXECUTE,
            here,
            hover,
        ),
        ToolSpec(
            "browser_select",
            "Choose an option in a <select> dropdown.",
            SelectArgs,
            Permission.EXECUTE,
            here,
            select,
            risk=risky_select,
        ),
        ToolSpec(
            "browser_drag",
            "Drag an element onto another element, or by dx/dy pixels (sliders).",
            DragArgs,
            Permission.EXECUTE,
            here,
            drag,
        ),
        ToolSpec(
            "browser_scroll",
            "Scroll an element into view, or scroll the page down by dy pixels.",
            ScrollArgs,
            Permission.READ,
            here,
            scroll,
        ),
        ToolSpec(
            "browser_upload",
            "Choose files for a file input. Only files from the project's uploads folder.",
            UploadArgs,
            Permission.WRITE,
            here,
            upload,
        ),
        ToolSpec(
            "browser_dialogs",
            "Set how alert/confirm/prompt dialogs are answered (default: accept). "
            "Dialog messages appear in the next page state.",
            DialogArgs,
            Permission.EXECUTE,
            here,
            dialogs,
        ),
        ToolSpec(
            "browser_windows",
            "Switch to another open browser window or tab by its number, or close the one "
            "on screen. Sentinel already moves into a window the site opens, and back when "
            "it closes; use this only to go back and forth yourself.",
            WindowArgs,
            Permission.EXECUTE,
            here,
            windows,
        ),
        ToolSpec(
            "browser_login",
            "Log in with the project's saved test account: types the saved user name and "
            "password into the boxes you name (you never see the password), then clicks the "
            "log-in button if given. Use this whenever a login form appears.",
            LoginArgs,
            Permission.EXECUTE,
            here,
            log_in,
            risk=risky_login,
        ),
        ToolSpec(
            "browser_read",
            "Re-read the current page state without acting.",
            NoArgs,
            Permission.READ,
            here,
            read,
        ),
    ]
    if paced:
        specs.append(person_tool(session, page_output))
    if login is None or login() is None:
        # Offered only when a login is saved, so the model never reaches for it in vain.
        specs = [spec for spec in specs if spec.name != "browser_login"]
    return [_with_words(_with_locators(spec, session, locators), session) for spec in specs]


# Arguments that name an element on the page (they get locators, and are healed).
ELEMENT_FIELDS = (
    "element", "target", "username_element", "password_element", "submit_element",
    "role_element",
)  # fmt: skip
AtMap = dict[str, dict[str, str]]


def _with_locators(spec: ToolSpec, session: BrowserSession, store: LocatorStore | None) -> ToolSpec:
    """Save the locators of the elements an action uses, and add them to the step's
    observation. A replay passes them back as ``at``: the element is then found by its
    locators, strongest first, and a fallback that works is reported as healed."""
    fields = [f for f in ELEMENT_FIELDS if f in spec.input_model.model_fields]
    if not fields:
        return spec
    model = create_model(
        spec.input_model.__name__,
        __base__=spec.input_model,
        at=(SkipJsonSchema[AtMap | None], None),
    )
    inner = spec.handler

    def handler(a: Any, ctx: ToolContext) -> ToolOutput:
        state = session.last_state
        page = _path(state.url).split("?", 1)[0] if state is not None else ""
        notes: list[str] = []
        at: AtMap = getattr(a, "at", None) or {}
        if at and state is not None:
            candidates = [clean(e.loc) for e in state.elements]
            updates: dict[str, str] = {}
            for field, saved in at.items():
                if field not in fields or not saved:
                    continue
                hit = find(saved, candidates)
                if hit is None:
                    raise UnknownElementError(
                        f"Could not find the element again on '{state.title}': none of its "
                        f"locators matches this page (best was {best(saved)})."
                    )
                el = state.elements[hit[0]]
                updates[field] = el.id
                note = heal_note(saved, hit[1])
                if note:
                    notes.append(note)
                    if store is not None:
                        store.healed(page, element_name(el), note)
            a = a.model_copy(update=updates)
        elif isinstance(a, Aimed) and getattr(a, "at", None) is None:
            _check_aim(session, a)
        used: AtMap = {}
        for field in fields:
            eid = getattr(a, field, None)
            el = state.element(str(eid)) if state is not None and eid else None
            if el is None:
                continue
            locs = clean(el.loc)
            if locs:
                used[field] = locs
                if store is not None:
                    store.used(page, element_name(el), locs, ctx.task_id)
        out = inner(a, ctx)
        extra = [*notes, used_line(used)] if used else notes
        if extra:
            out.observation = out.observation + "\n" + "\n".join(extra)
        return out

    return replace(spec, input_model=model, handler=handler)


def _check_aim(session: BrowserSession, a: Aimed) -> None:
    """The ID must still be the element that was meant, on the page as it is now."""
    element = str(getattr(a, "element", None) or "")
    state = session.last_state
    el = state.element(element) if state is not None and element else None
    if state is None or el is None:
        return  # no element, or an unknown ID: the action itself refuses it
    kind = f"{el.tag}[{el.type}]" if el.type else el.tag
    called = names(
        a.label, el.label or el.hint, element_name(el), f"{el.tag} {el.label}",
        f"{kind} {el.label}", f"{kind} '{el.label}'", el.describe(),
    )  # fmt: skip
    if not called and (el.label or not names(a.label)):  # one without words may be "unnamed"
        raise UnknownElementError(
            f"Nothing was touched: {element} is '{el.label or el.hint or UNNAMED}', not "
            f"'{a.label}'. Use the ID of the element the task needs, with its words as listed."
        )
    if el.tag in ("a", "button") and changed(el.label, session.element_words(element)[0]):
        raise StalePageError(
            f"Nothing was touched: '{el.label}' on '{state.title}' has changed since you looked. "
            "Call browser_read and choose again."
        )


_KIND = {"a": "link", "button": "button", "select": "dropdown", "textarea": "text box"}


def element_name(el: Element) -> str:
    """``link "Roles & Permissions"``: what a person would call the element."""
    kind = _KIND.get(el.tag, "")
    if el.tag == "input":
        kind = {"checkbox": "checkbox", "radio": "option", "submit": "button"}.get(
            el.type.lower(), "field"
        )
    kind = kind or (el.type if el.type in ("button", "link", "tab", "menuitem") else "")
    label = el.label or el.hint or el.id
    return f'{kind} "{label}"'.strip() if kind else f'"{label}"'


def element_locator(el: Element) -> str:
    """The element's most stable handle Sentinel knows today: its test id or id, else
    its link. (The full locator map with fallbacks comes in Stage A4.)"""
    if el.hint:
        return f"#{el.hint}"
    return el.href.split("?", 1)[0] if el.href else ""


def _path(url: str) -> str:
    parts = urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "") if url else ""


class PersonArgs(BaseModel):
    say: str = Field(
        description="The next step for the person, in plain words: what to click or type, "
        "named by the words on screen and where it is (for example: Click 'Bills' in the "
        "left menu)."
    )


# "Guide me" (ADR-034): how long to wait for the person, and how often to look.
PERSON_WAIT_S = 180.0
PERSON_POLL_S = 1.0


def _signature(state: PageState) -> tuple[str, ...]:
    return (state.url, state.title, *(f"{e.tag}:{e.label}" for e in state.elements))


def person_tool(
    session: BrowserSession, page_output: Callable[[PageState, ToolContext, str], ToolOutput]
) -> ToolSpec:
    """Tell the person the next step and wait until the page changes (they clicked,
    opened a page, a dialog appeared), then return the page as it is now."""

    def wait(a: PersonArgs, ctx: ToolContext) -> ToolOutput:
        before = _signature(session.read())
        deadline = time.monotonic() + PERSON_WAIT_S
        while time.monotonic() < deadline and not ctx.cancel.cancelled:
            time.sleep(PERSON_POLL_S)
            if _signature(session.read()) != before:
                time.sleep(PERSON_POLL_S)  # let the page settle
                return page_output(session.read(), ctx, "the person acted; the page now")
        if ctx.cancel.cancelled:
            return ToolOutput(observation="Stopped: the person ended the guided run.")
        return ToolOutput(
            observation=f"The page did not change for {int(PERSON_WAIT_S)} seconds after: "
            f"{a.say}. Say the step again more clearly, or record the case as blocked."
        )

    return ToolSpec(
        "wait_for_person",
        "Guide me: tell the person the next step (they do it themselves in the open "
        "browser), then wait until the page changes and see what they did. Never click "
        "or type for them, except logging in with browser_login.",
        PersonArgs,
        Permission.READ,
        lambda _a: session.current_url,
        wait,
        describe=lambda a: (f"Your turn: {a.say}", _path(session.current_url)),
    )


def _with_words(spec: ToolSpec, session: BrowserSession) -> ToolSpec:
    """Attach plain wording (ADR-026): a sentence naming the element by its label, and
    where: the page and the element's locator. Read before the action runs."""

    def lookup(element_id: str) -> Element | None:
        state = session.last_state
        return state.element(element_id) if state is not None else None

    def aimed(a: Any, field: str = "element") -> Element | None:
        """The element a call is about. A replay names it by its locators: its old number
        belongs to something else by now."""
        at: AtMap = getattr(a, "at", None) or {}
        saved = at.get(field)
        state = session.last_state
        if saved and state is not None:
            hit = find(saved, [clean(e.loc) for e in state.elements])
            return state.elements[hit[0]] if hit is not None else None
        return lookup(str(getattr(a, field, None) or ""))

    def where(el: Element | None) -> str:
        page = _path(session.current_url)
        if el is None:
            return page
        locator = element_locator(el)
        return " · ".join(
            p for p in (page, element_name(el) + (f" ({locator})" if locator else "")) if p
        )

    def on_element(verb: str) -> Callable[[Any], tuple[str, str]]:
        def describe(a: Any) -> tuple[str, str]:
            el = aimed(a)
            name = element_name(el) if el is not None else "an element"
            return f"{verb} {name}", where(el)

        return describe

    def typing(a: Any) -> tuple[str, str]:
        el = aimed(a)
        name = element_name(el) if el is not None else "a field"
        text = " ".join(str(a.text).split())
        shown = text if len(text) <= 40 else text[:39] + "..."
        return f'Type "{shown}" into {name}', where(el)

    def picking(a: Any) -> tuple[str, str]:
        el = aimed(a)
        name = element_name(el) if el is not None else "a dropdown"
        return f'Pick "{a.option}" in {name}', where(el)

    def opening(a: Any) -> tuple[str, str]:
        return f"Open {_path(str(a.url)) or a.url}", str(a.url)

    def login(a: Any) -> tuple[str, str]:
        return "Log in with the saved test account", where(aimed(a, "submit_element"))

    words: dict[str, Callable[[Any], tuple[str, str]]] = {
        "browser_open": opening,
        "browser_click": on_element("Click"),
        "browser_double_click": on_element("Double-click"),
        "browser_hover": on_element("Point at"),
        "browser_right_click": lambda a: (
            on_element("Right-click")(a) if a.element else ("Right-click the page", where(None))
        ),
        "browser_drag": on_element("Drag"),
        "browser_upload": on_element("Upload a file to"),
        "browser_type": typing,
        "browser_select": picking,
        "browser_login": login,
        "browser_read": lambda _a: ("Read the page", _path(session.current_url)),
        "browser_press": lambda a: (f"Press {a.key}", _path(session.current_url)),
        "browser_scroll": lambda _a: ("Scroll the page", _path(session.current_url)),
        "browser_windows": lambda a: (
            "Close this window" if a.action == "close" else f"Switch to window {a.window}",
            _path(session.current_url),
        ),
    }
    say = words.get(spec.name)
    if say is None:
        return spec

    def describe(a: Any) -> tuple[str, str]:
        said, place = say(a)
        why = " ".join(str(getattr(a, "why", "")).split())
        return said, " · ".join(t for t in (place, why and f"Why: {why}") if t)

    return replace(spec, describe=describe)
