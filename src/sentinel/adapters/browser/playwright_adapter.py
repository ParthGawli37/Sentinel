"""A single Playwright browser session, driven one action at a time.

Elements are given short IDs (``e1``, ``e2``...) by tagging the DOM with a
``data-sentinel-id`` attribute, so the model can say "click e4" instead of writing
selectors. IDs are refreshed after every action.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from playwright.sync_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Dialog,
    Page,
    Playwright,
    Request,
    Response,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError
from pydantic import BaseModel, Field

from sentinel.policy.risk import assess

_TAG_ELEMENTS_JS = """
() => {
  const sel = 'a[href], button, input, select, textarea, summary, [role=button], [role=link],' +
              ' [role=tab], [role=slider], [role=option], [role=menuitem],' +
              ' [role=menuitemcheckbox], [role=menuitemradio], [role=combobox],' +
              ' [role=checkbox], [role=radio], [role=switch], [role=treeitem], [cmdk-item],' +
              ' [onclick], [ondblclick], [draggable=true], [contenteditable=true],' +
              ' .ui-slider-handle';
  // Open popups (dropdowns, menus, dialogs) are often drawn in a "portal" at the end of
  // the page while the rest is hidden: list what is in them first.
  const popupSel = '[data-radix-popper-content-wrapper], [role=listbox], [role=menu],' +
                   ' [role=dialog], [role=alertdialog], [cmdk-root], .dropdown-menu.show,' +
                   ' .MuiPopover-root, .ant-select-dropdown';
  const out = [];
  let n = 0;
  const seen = new Set();
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || style.visibility === 'hidden') return false;
    // closed menus and drawers: hidden from assistive tech, inert, or off to the side
    if (el.closest('[aria-hidden="true"], [inert]')) return false;
    return !(r.right <= 0 || r.left >= document.documentElement.scrollWidth);
  };
  const add = (el, root, shadow, popup) => {
    if (n >= 150 || seen.has(el)) return;
    seen.add(el);
    if (!shown(el)) return;
    n += 1;
    const id = 'e' + n;
    el.setAttribute('data-sentinel-id', id);
    const tag = el.tagName;
    const forLabel = el.id
      ? root.querySelector('label[for="' + CSS.escape(el.id) + '"]') : null;
    const ownText = (tag === 'SELECT' || tag === 'TEXTAREA') ? '' : (el.innerText || '');
    const isChoice = tag === 'INPUT' && /^(checkbox|radio)$/i.test(el.type);
    const label = [
      el.getAttribute('aria-label'), forLabel && forLabel.innerText, ownText,
      el.getAttribute('placeholder'),
      isChoice || /^password$/i.test(el.type) ? el.id : el.value, el.getAttribute('name'),
      el.getAttribute('title'), el.id
    ].map(v => (v || '').trim().replace(/\\s+/g, ' ')).find(v => v) || '';
    const options = el.tagName === 'SELECT'
      ? Array.from(el.options).slice(0, 15).map(o => o.label || o.value) : [];
    out.push({
      id, tag: el.tagName.toLowerCase(),
      type: el.getAttribute('type') || el.getAttribute('role') || '',
      label: label.slice(0, 80), href: el.getAttribute('href') || '',
      hint: (el.id || el.getAttribute('data-test') || el.getAttribute('data-testid') || '')
        .slice(0, 60),
      options, shadow, popup
    });
  };
  for (const layer of document.querySelectorAll(popupSel)) {
    if (!shown(layer) && !layer.querySelector(sel)) continue;
    for (const el of layer.querySelectorAll(sel)) add(el, document, false, true);
  }
  const visit = (root, shadow) => {
    for (const el of root.querySelectorAll(sel)) add(el, root, shadow, false);
    for (const host of root.querySelectorAll('*')) {
      if (host.shadowRoot) visit(host.shadowRoot, true);
    }
  };
  visit(document, false);
  return out;
}
"""


class Element(BaseModel):
    id: str
    tag: str
    type: str = ""
    label: str = ""
    href: str = ""
    options: list[str] = Field(default_factory=list[str])
    shadow: bool = False
    popup: bool = False  # inside an open dropdown, menu or dialog
    hint: str = ""  # the element's id or test id, to tell same-label elements apart

    def describe(self) -> str:
        kind = f"{self.tag}[{self.type}]" if self.type else self.tag
        extra = f" -> {self.href}" if self.href else ""
        if self.options:
            extra += " options: " + ", ".join(repr(o) for o in self.options)
        if self.hint and self.hint.lower() != self.label.lower():
            extra += f" #{self.hint}"
        if self.shadow:
            extra += " (in shadow DOM)"
        if self.popup:
            extra += " (in open popup)"
        return f"{self.id}: {kind} '{self.label}'{extra}"


# What an element says about itself right now (ADR-024): its words, link, ids, classes,
# and those of its icons, plus the text of the dialog it sits in.
_ELEMENT_WORDS_JS = """
(el) => {
  const attrs = ['aria-label', 'title', 'value', 'name', 'id', 'href', 'class',
                 'data-test', 'data-testid', 'data-action', 'data-original-title'];
  const words = [(el.innerText || '').slice(0, 200)];
  const nodes = [el, ...Array.from(el.querySelectorAll('*')).slice(0, 10)];
  for (const n of nodes) {
    for (const a of attrs) {
      const v = n.getAttribute(a);
      if (v) words.push(String(v).slice(0, 200));
    }
    if (n.tagName && n.tagName.toLowerCase() === 'title') words.push(n.textContent || '');
  }
  const box = el.closest('[role=dialog], [role=alertdialog], dialog, .modal, .swal2-popup,' +
                         ' .oxd-dialog-container-default, .ant-modal, .MuiDialog-root');
  return {words, dialog: box ? (box.innerText || '').slice(0, 400) : ''};
}
"""


class StalePageError(Exception):
    """The agent acted on element IDs from a page that is no longer showing."""


class UnknownElementError(Exception):
    """The agent named an element ID that is not on the current page."""


class ClickBlockedError(Exception):
    """A click could not reach its element (an open popup covers the page, or it is
    disabled)."""


class PageLoadError(Exception):
    """An address did not load (an HTTP error with no page, or a network error)."""


# Analytics, ads, tag and monitoring hosts: a failure there (often an ad blocker or a
# test network) says nothing about the app under test.
NOISE_HOSTS = (
    "google-analytics.com",
    "googletagmanager.com",
    "googleadservices.com",
    "googlesyndication.com",
    "doubleclick.net",
    "connect.facebook.net",
    "hotjar.com",
    "hotjar.io",
    "clarity.ms",
    "segment.com",
    "segment.io",
    "mixpanel.com",
    "amplitude.com",
    "nr-data.net",
    "browser-intake-datadoghq.com",
    "sentry.io",
    "fullstory.com",
    "intercom.io",
)
# Requests the page cannot work without; a 5xx or a network failure on these is a
# problem. Images, fonts and styles are only reported.
VITAL_TYPES = ("document", "script", "xhr", "fetch")


def is_noise(url: str) -> bool:
    """Requests whose failure says nothing about the app (browsers ask for these, or they
    go to analytics, ads or monitoring services)."""
    path = url.split("?", 1)[0].lower()
    if path.endswith("/favicon.ico") or path.endswith("/apple-touch-icon.png"):
        return True
    host = urlsplit(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in NOISE_HOSTS)


def breaks_page(url: str, resource_type: str, status: int | None, failure: str = "") -> bool:
    """True when a failed request means the app itself is broken (ADR-022).

    Network failures and 5xx answers on documents, scripts and API calls count. A 4xx on
    an API call does not: negative tests expect 400/401/422 answers, so those are shown
    to the model but do not fail the step. Requests the browser itself abandons
    (``net::ERR_ABORTED``, e.g. when a new page opens) and noise hosts never count.
    """
    if is_noise(url) or resource_type not in VITAL_TYPES:
        return False
    if failure:
        return "ERR_ABORTED" not in failure
    return status is not None and status >= 500


def is_browser_notice(text: str) -> bool:
    """Console errors the browser itself writes about page policy, not app failures."""
    return text.startswith(("Permissions policy violation", "[Violation]", "[Deprecation]"))


class PageState(BaseModel):
    url: str
    title: str
    status: int | None = None
    text: str = ""
    elements: list[Element] = Field(default_factory=list[Element])
    console_errors: list[str] = Field(default_factory=list[str])
    failed_requests: list[str] = Field(default_factory=list[str])
    broken_requests: list[str] = Field(default_factory=list[str])  # breaks_page() ones
    api_calls: list[str] = Field(default_factory=list[str])  # the page's fetch/XHR calls
    dialogs: list[str] = Field(default_factory=list[str])
    action: str = ""

    def element(self, element_id: str) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def summary(self, max_text: int = 1500) -> str:
        lines: list[str] = []
        if self.action:
            lines.append(f"Done: {self.action}")
        lines += [f"Now on page: '{self.title}' at {self.url}"]
        if self.status is not None:
            lines.append(f"HTTP status: {self.status}")
        if self.console_errors:
            lines.append("Console errors: " + " | ".join(self.console_errors[:5]))
        if self.failed_requests:
            lines.append("Failed requests: " + " | ".join(self.failed_requests[:5]))
        if self.api_calls:
            lines.append(
                "API calls the page made (the network log; this is what DevTools would "
                "show): " + " | ".join(self.api_calls[-8:])
            )
        if self.dialogs:
            lines.append("Dialogs shown: " + " | ".join(self.dialogs[:5]))
        if any(e.popup for e in self.elements):
            lines.append(
                "A dropdown, menu or dialog is open: its items are listed first, marked "
                "'(in open popup)'. Click one of them to choose it, type into its search box "
                "if it has one, or press Escape to close it. The page behind it cannot be "
                "clicked while it is open."
            )
        lines.append("Interactive elements (IDs are valid for this page only):")
        if self.elements:
            lines.extend(f"  {e.describe()}" for e in self.elements)
        else:
            lines.append("  (none)")
        lines.append("Visible text:")
        lines.append(self.text[:max_text])
        return "\n".join(lines)


def default_channel() -> str:
    """Microsoft Edge is always present on Windows; elsewhere use bundled Chromium."""
    return "msedge" if sys.platform == "win32" else "chromium"


def _navigating(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "context was destroyed" in msg or "navigat" in msg or "target closed" in msg


# Visible error or status messages a form shows after a submit.
_MESSAGE_JS = """() => [...document.querySelectorAll(
  '[role=alert], [aria-live], .error, .alert, .toast, [class*=error], [class*=Error],'
  + ' [class*=invalid], [class*=snackbar], mat-error')]
  .filter(e => e.offsetParent !== null && e.innerText.trim()).map(e => e.innerText.trim())
  .join(' | ').slice(0, 300)"""


class CookieJar(Protocol):
    """Keeps the site's session cookies between runs (the OS keyring in the app)."""

    def load(self) -> list[dict[str, Any]]: ...
    def save(self, cookies: list[dict[str, Any]]) -> None: ...


class BrowserSession:
    """Lazily starts one browser and page; must be used from a single thread.

    With a ``cookies`` jar the site's cookies are put back when the browser starts and
    saved when it closes, so a login lasts from one run to the next."""

    def __init__(
        self,
        *,
        channel: str | None = None,
        headless: bool = True,
        cookies: CookieJar | None = None,
    ) -> None:
        self.channel = channel or default_channel()
        self.headless = headless
        self._cookies = cookies
        self._context: BrowserContext | None = None
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._page: Page | None = None
        self._console: list[str] = []
        self._failed: list[str] = []
        self._broken: list[str] = []
        self._api: list[str] = []
        self._dialogs: list[str] = []
        self.dialog_action = "accept"
        self.risky_allowed = False  # set while a click allowed as risky runs (ADR-024)
        self.prompt_text = ""
        self._last: PageState | None = None
        self.reopened = False  # set when a closed window had to be opened again

    def element_words(self, element_id: str) -> tuple[list[str], str]:
        """What the element says right now, read from the live page: its words, link,
        ids and classes (and its icons'), and the text of the dialog it is in. Empty when
        it cannot be read (the click then reports the problem itself)."""
        if self._page is None or self._page.is_closed():
            return [], ""
        try:
            handle = self._page.query_selector(f"[data-sentinel-id='{element_id}']")
            if handle is None:
                return [], ""
            raw: Any = handle.evaluate(_ELEMENT_WORDS_JS)
        except PlaywrightError:
            return [], ""
        return [str(w) for w in raw.get("words", [])], str(raw.get("dialog", ""))

    @property
    def last_state(self) -> PageState | None:
        """The page as the model last saw it (its element IDs refer to this)."""
        return self._last

    @property
    def current_url(self) -> str:
        return self._page.url if self._page is not None else ""

    def _ensure(self) -> Page:
        if self._page is not None and self._page.is_closed():
            self._reopen()
        if self._page is None:
            self._pw = sync_playwright().start()
            self._browser = _launch(self._pw, self.channel, self.headless)
            context = self._browser.new_context(viewport={"width": 1280, "height": 800})
            if self._cookies is not None:
                with contextlib.suppress(PlaywrightError, ValueError, TypeError):
                    context.add_cookies(self._cookies.load())  # type: ignore[arg-type]
            self._context = context
            self._page = self._new_page(context)
        return self._page

    def _reopen(self) -> None:
        """The window was closed under us (closed by hand, or Ctrl+C reached the browser):
        start again and go back to the page the agent last saw."""
        back = self._last.url if self._last is not None else ""
        alive = self._browser is not None and self._browser.is_connected()
        if alive and self._context is not None:
            with contextlib.suppress(PlaywrightError):
                self._page = self._new_page(self._context)
        if not alive or self._page is None or self._page.is_closed():
            with contextlib.suppress(PlaywrightError, RuntimeError):
                if self._pw is not None:
                    self._pw.stop()
            self._pw = self._browser = self._context = self._page = None
            self._ensure()
        if back.startswith(("http://", "https://")) and self._page is not None:
            with contextlib.suppress(PlaywrightError):
                self._page.goto(back, wait_until="domcontentloaded", timeout=30_000)
        self._last = None
        self.reopened = True

    def _new_page(self, context: BrowserContext) -> Page:
        page = context.new_page()
        page.on("console", self._on_console)
        page.on("pageerror", lambda e: self._console.append(str(e)))
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)
        page.on("dialog", self._on_dialog)
        return page

    def _on_console(self, msg: ConsoleMessage) -> None:
        if (
            msg.type == "error"
            and not is_noise(str(msg.location.get("url", "")))
            and not is_browser_notice(msg.text)
        ):
            self._console.append(msg.text)

    def _on_response(self, resp: Response) -> None:
        kind = ""
        with contextlib.suppress(PlaywrightError):
            kind = resp.request.resource_type
        if resp.status >= 400 and not is_noise(resp.url):
            self._failed.append(f"{resp.status} {resp.url}")
            if breaks_page(resp.url, kind, resp.status):
                self._broken.append(f"{resp.status} {resp.url}")
        with contextlib.suppress(PlaywrightError):
            if resp.request.resource_type in ("xhr", "fetch") and len(self._api) < 40:
                self._api.append(f"{resp.request.method} {resp.status} {resp.url[:160]}")

    def _on_request_failed(self, request: Request) -> None:
        """No answer at all: connection refused, DNS, CORS, timeout."""
        with contextlib.suppress(PlaywrightError):
            failure = request.failure or "failed"
            url, kind = request.url, request.resource_type
            if is_noise(url) or "ERR_ABORTED" in failure:
                return
            self._failed.append(f"{failure} {url}")
            if breaks_page(url, kind, None, failure):
                self._broken.append(f"{failure} {url}")

    def _on_dialog(self, dialog: Dialog) -> None:
        risk = assess(dialog.message) if dialog.type == "confirm" else None
        if risk is not None and not self.risky_allowed:
            # "Delete this record?" after a click nobody allowed as risky: say no (ADR-024).
            self._dialogs.append(
                f"confirm: '{dialog.message}' (dismissed: it {risk[1]}; a person must allow it)"
            )
            dialog.dismiss()
            return
        self._dialogs.append(f"{dialog.type}: '{dialog.message}' ({self.dialog_action}ed)")
        if self.dialog_action == "accept":
            if dialog.type == "prompt":
                dialog.accept(self.prompt_text)
            else:
                dialog.accept()
        else:
            dialog.dismiss()

    def _state(self, status: int | None = None, action: str = "") -> PageState:
        page = self._ensure()
        raw, text = self._read_page(page)
        state = PageState(
            url=page.url,
            title=page.title(),
            status=status,
            text=" ".join(text.split()),
            elements=[Element.model_validate(e) for e in raw],
            console_errors=list(self._console),
            failed_requests=list(self._failed),
            broken_requests=list(self._broken),
            api_calls=list(self._api),
            dialogs=list(self._dialogs),
            action=action,
        )
        self._console.clear()
        self._failed.clear()
        self._broken.clear()
        self._api.clear()
        self._dialogs.clear()
        self._last = state
        return state

    def _read_page(self, page: Page) -> tuple[list[dict[str, str]], str]:
        """Tag elements and read the text. A click that starts a navigation can destroy
        the page mid-read: wait for the new page and read again. Pages drawn by script
        (single-page apps) can be empty for a moment after loading: wait for them."""
        raw: list[dict[str, str]] = []
        text = ""
        for attempt in range(6):
            try:
                page.wait_for_load_state("domcontentloaded")
                raw = page.evaluate(_TAG_ELEMENTS_JS)
                text = page.inner_text("body") if page.query_selector("body") else ""
            except PlaywrightError as exc:
                if attempt >= 2 or not _navigating(exc):
                    raise
                page.wait_for_timeout(500)
                continue
            if raw or attempt >= 5:
                break
            page.wait_for_timeout(500)
        return raw, text

    def goto(self, url: str) -> PageState:
        page = self._ensure()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        except PlaywrightError as exc:
            reason = next((w for w in str(exc).split() if w.startswith("net::")), "")
            if not reason:
                raise
            # Leave the browser's own error page, so the next step starts on a real one.
            # The browser now shows its own error page (and page.url may not even say
            # so). Open the page the agent last saw in a fresh tab and close this one.
            back = self._last.url if self._last is not None else ""
            if back.startswith(("http://", "https://")) and self._context is not None:
                fresh = self._new_page(self._context)
                with contextlib.suppress(PlaywrightError):
                    fresh.goto(back, wait_until="domcontentloaded", timeout=30_000)
                with contextlib.suppress(PlaywrightError):
                    page.close()
                self._page = page = fresh
            raise PageLoadError(
                f"{url} did not load ({reason.removeprefix('net::')}): the address is wrong "
                "or the page does not exist. Use the links on the page instead of guessing "
                f"addresses. Now on: {page.url or 'a blank page'}."
            ) from exc
        # Let images and scripts finish so their errors are caught; don't hang on slow ads.
        with contextlib.suppress(PlaywrightError):
            page.wait_for_load_state("load", timeout=5_000)
        return self._state(resp.status if resp is not None else None, action=f"opened {url}")

    def _target(self, element_id: str) -> tuple[Page, str, str]:
        """Check the ID belongs to the page on screen; return (page, selector, description)."""
        page = self._ensure()
        last = self._last
        if last is None:
            raise StalePageError("No page has been read yet. Open a page first.")
        if page.url != last.url:
            raise StalePageError(
                f"The page changed to {page.url} since you last looked at {last.url}. "
                "Call browser_read and use the new element IDs."
            )
        el = last.element(element_id)
        if el is None:
            known = f"e1..e{len(last.elements)}" if last.elements else "none"
            raise UnknownElementError(
                f"{element_id} is not on the current page '{last.title}' ({last.url}). "
                f"Valid IDs here: {known}."
            )
        where = f"on '{last.title}'"
        return page, f"[data-sentinel-id='{element_id}']", f"{el.describe()} {where}"

    def _settle(self, page: Page) -> None:
        page.wait_for_timeout(300)

    def click(self, element_id: str) -> PageState:
        page, sel, desc = self._target(element_id)
        before = page.url
        try:
            page.click(sel, timeout=10_000)
        except PlaywrightError as exc:
            # The click went through and the page moved on (a login, a link): that is
            # success, not an error. Anything else is a real failure.
            if page.url == before and not _navigating(exc):
                el = self._last.element(element_id) if self._last is not None else None
                popup = self._last is not None and any(e.popup for e in self._last.elements)
                if popup and el is not None and not el.popup:
                    raise ClickBlockedError(
                        f"{element_id} cannot be clicked: a dropdown or menu is open over the "
                        "page. Click one of its items (marked '(in open popup)'), or press "
                        "Escape to close it first."
                    ) from exc
                if "Timeout" in str(exc):
                    raise ClickBlockedError(
                        f"{element_id} did not respond to the click within 10 s (covered, "
                        "disabled or not ready). Call browser_read to see the page now, then "
                        "try another element; do not click it again the same way."
                    ) from exc
                raise
        self._settle(page)
        if page.url != before:
            with contextlib.suppress(PlaywrightError):
                page.wait_for_load_state("load", timeout=5_000)
        return self._state(action=f"clicked {desc}")

    def wait_for_change(self, before_url: str, seconds: float = 15.0) -> PageState:
        """After a submit (a login): wait until the page moves on or shows a message.
        Single-page apps sign in in the background, so the address changes late."""
        page = self._ensure()
        waited = 0.0
        while waited < seconds:
            if page.url != before_url:
                with contextlib.suppress(PlaywrightError):
                    page.wait_for_load_state("load", timeout=5_000)
                break
            with contextlib.suppress(PlaywrightError):
                shown = page.evaluate(_MESSAGE_JS)
                if shown:
                    break
            page.wait_for_timeout(500)
            waited += 0.5
        return self._state(action=f"waited for the page after submitting ({page.url})")

    def double_click(self, element_id: str) -> PageState:
        page, sel, desc = self._target(element_id)
        page.dblclick(sel, timeout=10_000)
        self._settle(page)
        return self._state(action=f"double-clicked {desc}")

    def hover(self, element_id: str) -> PageState:
        page, sel, desc = self._target(element_id)
        page.hover(sel, timeout=10_000)
        self._settle(page)
        return self._state(action=f"hovered over {desc}")

    def fill(self, element_id: str, text: str, *, shown_as: str = "") -> PageState:
        """``shown_as`` names what was typed instead of showing it ("the saved password")."""
        page, sel, desc = self._target(element_id)
        shown = shown_as or repr(text)
        try:
            page.fill(sel, text, timeout=10_000)
        except PlaywrightError as exc:
            if "not an <input>" not in str(exc) or shown_as:
                raise
            # A custom dropdown or combobox button: open it and type, as a person would
            # (many of them search or jump as you type).
            page.click(sel, timeout=10_000)
            self._settle(page)
            page.keyboard.type(text, delay=30)
            self._settle(page)
            return self._state(
                action=f"{desc} is not a text box: clicked it and typed {shown} on the "
                "keyboard. If a list opened, click the matching item (in open popup)"
            )
        return self._state(action=f"typed {shown} into {desc}")

    def select(self, element_id: str, option: str) -> PageState:
        page, sel, desc = self._target(element_id)
        try:
            page.select_option(sel, label=option, timeout=5_000)
        except PlaywrightError:
            page.select_option(sel, value=option, timeout=5_000)
        self._settle(page)
        return self._state(action=f"selected {option!r} in {desc}")

    def drag(self, source_id: str, target_id: str | None, dx: int = 0, dy: int = 0) -> PageState:
        page, src, desc = self._target(source_id)
        if target_id:
            _, dst, tdesc = self._target(target_id)
            page.drag_and_drop(src, dst, timeout=10_000)
            action = f"dragged {desc} onto {tdesc}"
        else:
            box = page.locator(src).bounding_box()
            if box is None:
                raise UnknownElementError(f"{source_id} has no position on screen.")
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + dx, y + dy, steps=10)
            page.mouse.up()
            action = f"dragged {desc} by ({dx}, {dy}) pixels"
        self._settle(page)
        return self._state(action=action)

    def scroll(self, element_id: str | None = None, dy: int = 600) -> PageState:
        page = self._ensure()
        if element_id:
            page, sel, desc = self._target(element_id)
            page.locator(sel).scroll_into_view_if_needed(timeout=10_000)
            action = f"scrolled to {desc}"
        else:
            page.mouse.wheel(0, dy)
            action = f"scrolled the page by {dy} pixels"
        self._settle(page)
        return self._state(action=action)

    def upload(self, element_id: str, files: list[Path]) -> PageState:
        page, sel, desc = self._target(element_id)
        page.set_input_files(sel, [str(f) for f in files], timeout=10_000)
        self._settle(page)
        names = ", ".join(f.name for f in files)
        return self._state(action=f"chose file(s) {names} in {desc}")

    def press(self, key: str) -> PageState:
        page = self._ensure()
        page.keyboard.press(key)
        self._settle(page)
        return self._state(action=f"pressed {key}")

    def read(self) -> PageState:
        return self._state()

    def screenshot(self, full_page: bool = False) -> bytes:
        return self._ensure().screenshot(full_page=full_page, type="png")

    def close(self) -> None:
        if self._cookies is not None and self._context is not None:
            with contextlib.suppress(PlaywrightError):
                self._cookies.save([dict(c) for c in self._context.cookies()])
        self._context = None
        if self._browser is not None:
            self._browser.close()
        if self._pw is not None:
            self._pw.stop()
        self._pw = self._browser = self._page = None
        self._last = None


def print_pdf(html_path: str, pdf_path: str, channel: str | None = None) -> None:
    """Print an HTML file to PDF with headless Chromium (ADR-003)."""
    with sync_playwright() as pw:
        browser = _launch(pw, channel or default_channel(), headless=True)
        page = browser.new_page()
        page.goto(Path(html_path).resolve().as_uri(), wait_until="load")
        page.pdf(
            path=pdf_path,
            format="A4",
            print_background=True,
            margin={"top": "15mm", "bottom": "15mm", "left": "12mm", "right": "12mm"},
        )
        browser.close()


WATCH_SLOW_MO = 250  # ms between actions when a person watches the browser


def _launch(pw: Playwright, channel: str, headless: bool) -> Browser:
    slow = 0 if headless else WATCH_SLOW_MO  # slow enough to follow, fast enough to wait for
    if channel == "chromium":
        return pw.chromium.launch(headless=headless, slow_mo=slow)
    return pw.chromium.launch(headless=headless, channel=channel, slow_mo=slow)
