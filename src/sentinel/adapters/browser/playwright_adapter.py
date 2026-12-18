"""A single Playwright browser session, driven one action at a time.

Elements are given short IDs (``e1``, ``e2``...) by tagging the DOM with a
``data-sentinel-id`` attribute, so the model can say "click e4" instead of writing
selectors. IDs are refreshed after every action.
"""

from __future__ import annotations

import contextlib
import re
import sys
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from playwright.sync_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Dialog,
    Frame,
    Locator,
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
(args) => {
  const start = args.start, limit = args.limit;
  const sel = 'a[href], button, input, select, textarea, summary, [role=button], [role=link],' +
              ' [role=tab], [role=slider], [role=option], [role=menuitem],' +
              ' [role=menuitemcheckbox], [role=menuitemradio], [role=combobox],' +
              ' [role=checkbox], [role=radio], [role=switch], [role=treeitem], [cmdk-item],' +
              ' [onclick], [ondblclick], [draggable=true], [contenteditable=true],' +
              ' .ui-slider-handle, mat-option, .mat-mdc-option, .ng-option,' +
              ' .select2-results__option, [class*=__option], .ant-select-item-option,' +
              ' .dropdown-item, .MuiMenuItem-root, .MuiListItemButton-root, .v-list-item,' +
              ' .p-dropdown-item, .el-select-dropdown__item';
  // Open popups (dropdowns, menus, dialogs) are often drawn in a "portal" at the end of
  // the page while the rest is hidden: list what is in them first.
  const popupSel = '[data-radix-popper-content-wrapper], [role=listbox], [role=menu],' +
                   ' [role=dialog], [role=alertdialog], [aria-modal=true], dialog[open],' +
                   ' [cmdk-root], .dropdown-menu.show, .modal.show, .modal.in,' +
                   ' .cdk-overlay-pane, .MuiPopover-root, .MuiDialog-root, .MuiMenu-root,' +
                   ' .ant-select-dropdown, .ant-dropdown, .ant-modal-wrap, .swal2-popup,' +
                   ' .select2-dropdown, .ng-dropdown-panel, [class*=-menu-list],' +
                   ' .v-overlay--active, .p-dialog, .p-overlay, .el-popper,' +
                   ' .oxd-dialog-container-default';
  for (const old of document.querySelectorAll('[data-sentinel-id]')) {
    old.removeAttribute('data-sentinel-id');
  }
  const out = [];
  let n = start;
  const seen = new Set();
  const vw = window.innerWidth, vh = window.innerHeight;
  const box = (el) => el.getBoundingClientRect();
  const shown = (el, inPopup) => {
    const r = box(el);
    const style = window.getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || style.visibility === 'hidden') return false;
    // closed menus and drawers: hidden from assistive tech, inert, or off to the side.
    // An open popup is trusted: some apps mark their own dialog aria-hidden.
    if (!inPopup && el.closest('[aria-hidden="true"], [inert]')) return false;
    return !(r.right <= 0 || r.left >= document.documentElement.scrollWidth);
  };
  const pointer = (el) => {
    const c = window.getComputedStyle(el).cursor;
    return c === 'pointer';
  };
  // Elements a person can click although nothing in the markup says so: the app listens
  // for clicks in script and shows a hand cursor. Only the outermost one of a run of such
  // elements (the row, not the text inside it), and not inside a real control.
  const looksClickable = (el) => {
    if (!pointer(el) || el.matches('html, body, label') || el.closest(sel)) return false;
    if (el.parentElement && pointer(el.parentElement)) return false;
    if (el.querySelector(sel)) return false;
    return (el.innerText || el.getAttribute('aria-label') || el.title || '').trim() !== '';
  };
  const add = (el, root, shadow, popup) => {
    if (n - start >= limit || seen.has(el)) return;
    seen.add(el);
    if (!shown(el, popup)) return;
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
      type: el.getAttribute('type') || el.getAttribute('role') ||
            (el.matches(sel) ? '' : 'clickable'),
      label: label.slice(0, 80), href: el.getAttribute('href') || '',
      hint: (el.id || el.getAttribute('data-test') || el.getAttribute('data-testid') || '')
        .slice(0, 60),
      options, shadow, popup
    });
  };
  // One pass over the page: script-only clickables, and floating panels (fixed or
  // absolute, stacked above the page) that are not the site's own top bar or side menu.
  const all = Array.from(document.body ? document.body.querySelectorAll('*') : []).slice(0, 5000);
  const clickables = [];
  const floating = [];
  let backdrop = null;
  for (const el of all) {
    if (looksClickable(el)) clickables.push(el);
    const st = window.getComputedStyle(el);
    if (st.position !== 'fixed' && st.position !== 'absolute') continue;
    const z = parseInt(st.zIndex, 10);
    if (!(z >= 10) || st.display === 'none' || st.visibility === 'hidden') continue;
    const r = box(el);
    if (r.width === 0 || r.height === 0) continue;
    const covers = r.width >= vw * 0.9 && r.height >= vh * 0.9;
    if (covers && (backdrop === null || z >= backdrop.z)) backdrop = {el, z};
    floating.push({el, z, r, covers});
  }
  const isBar = (r) => (r.width >= vw * 0.9 && r.height < vh * 0.25) ||
                       (r.height >= vh * 0.9 && r.width < vw * 0.35 && r.left <= 1);
  const layers = Array.from(document.querySelectorAll(popupSel));
  // A panel holds a choice (two or more things to click); a lone floating button (a chat
  // bubble, "back to top") is not a popup.
  const choices = (el) => el.querySelectorAll(sel).length +
                          clickables.filter(c => el.contains(c)).length;
  for (const f of floating) {
    if (choices(f.el) < 2) continue;
    if (backdrop ? f.z >= backdrop.z : !isBar(f.r) && !f.covers) layers.push(f.el);
  }
  layers.sort((a, b) => {
    const za = parseInt(window.getComputedStyle(a).zIndex, 10) || 0;
    const zb = parseInt(window.getComputedStyle(b).zIndex, 10) || 0;
    return zb - za;
  });
  const inLayer = (el) => layers.some(l => l.contains(el));
  for (const layer of layers) {
    if (!shown(layer, true) && !layer.querySelector(sel)) continue;
    const items = Array.from(layer.querySelectorAll(sel)).concat(
      clickables.filter(c => layer.contains(c)));
    items.sort((a, b) => (a.compareDocumentPosition(b) & 2 ? 1 : -1));
    for (const el of items) add(el, document, false, true);
  }
  const byPlace = (a, b) => (a.compareDocumentPosition(b) & 2 ? 1 : -1);
  const visit = (root, shadow) => {
    const items = Array.from(root.querySelectorAll(sel));
    if (root === document) items.push(...clickables);
    items.sort(byPlace);
    for (const el of items) add(el, root, shadow, root === document && inLayer(el));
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
    frame: str = ""  # the embedded frame (iframe) it is in, by its title; "" for the page

    def describe(self) -> str:
        kind = f"{self.tag}[{self.type}]" if self.type else self.tag
        extra = f" -> {self.href}" if self.href else ""
        if self.options:
            extra += " options: " + ", ".join(repr(o) for o in self.options)
        if self.hint and self.hint.lower() != self.label.lower():
            extra += f" #{self.hint}"
        if self.shadow:
            extra += " (in shadow DOM)"
        if self.frame:
            extra += f" (in frame '{self.frame}')"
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


MAX_ELEMENTS = 150  # listed per page, frames included


def _covered_by(error: str) -> str:
    """What Playwright says lies over the element ("<div class="backdrop"> intercepts
    pointer events"), or "" when nothing does."""
    found = re.search(r"(<[^>]{1,120}>)[^<]{0,40}intercepts pointer events", error)
    return found.group(1) if found else ""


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
    windows: list[str] = Field(default_factory=list[str])  # every open window, this one marked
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
        if len(self.windows) > 1:
            lines.append(
                "Open browser windows (browser_windows switches or closes them): "
                + " | ".join(self.windows)
            )
        if any(e.popup for e in self.elements):
            lines.append(
                "A dropdown, menu or dialog is open: its items are listed first, marked "
                "'(in open popup)'. Click one of them to choose it, type into its search box "
                "if it has one, or close it (its Close or Cancel button, or Escape). The page "
                "behind it may not take clicks while it is open."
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
        self._frames: dict[str, Frame] = {}  # element ID -> the iframe it is in
        self._watched: list[Page] = []  # windows whose events Sentinel listens to
        self._opened: list[Page] = []  # windows the site opened since the last look
        self._behind: list[Page] = []  # windows left for a newer one, to go back to
        self._window_note = ""
        self._acting: tuple[str, str, str] | None = None  # the element being acted on
        # Browser confirms ("Delete all history?") that came up when an element was clicked
        # and were dismissed as risky: the next click on it is judged by them (ADR-028).
        self._confirms: dict[tuple[str, str, str], str] = {}

    def element_words(self, element_id: str) -> tuple[list[str], str]:
        """What the element says right now, read from the live page: its words, link,
        ids and classes (and its icons'), and the text of the dialog it is in. Empty when
        it cannot be read (the click then reports the problem itself)."""
        if self._page is None or self._page.is_closed():
            return [], ""
        try:
            loc = self._locator(self._page, element_id)
            if loc.count() == 0:
                return [], ""
            raw: Any = loc.evaluate(_ELEMENT_WORDS_JS, timeout=2_000)
        except PlaywrightError:
            return [], ""
        return [str(w) for w in raw.get("words", [])], str(raw.get("dialog", ""))

    def confirm_text(self, element_id: str) -> str:
        """The risky browser confirm this element brought up last time it was clicked
        (dismissed then), or ""."""
        el = self._last.element(element_id) if self._last is not None else None
        return self._confirms.get(self._key(el), "") if el is not None else ""

    def _key(self, el: Element) -> tuple[str, str, str]:
        url = self._last.url if self._last is not None else ""
        return url.split("#", 1)[0], el.label, el.hint

    def _locator(self, page: Page, element_id: str) -> Locator:
        frame = self._frames.get(element_id)
        if frame is None or frame.is_detached():
            frame = page.main_frame
        return frame.locator(f"[data-sentinel-id='{element_id}']").first

    @property
    def last_state(self) -> PageState | None:
        """The page as the model last saw it (its element IDs refer to this)."""
        return self._last

    @property
    def current_url(self) -> str:
        return self._page.url if self._page is not None else ""

    def _ensure(self) -> Page:
        if self._page is not None and self._page.is_closed() and not self._back_to_window():
            self._reopen()
        if self._page is None:
            self._pw = sync_playwright().start()
            self._browser = _launch(self._pw, self.channel, self.headless)
            context = self._browser.new_context(viewport={"width": 1280, "height": 800})
            if self._cookies is not None:
                with contextlib.suppress(PlaywrightError, ValueError, TypeError):
                    context.add_cookies(self._cookies.load())  # type: ignore[arg-type]
            context.on("page", self._on_window)
            self._context = context
            self._page = self._new_page(context)
        return self._page

    def _on_window(self, page: Page) -> None:
        """The site opened a window or tab (window.open, a target=_blank link, a sign-in
        or approval popup): listen to it now, look at it on the next read."""
        self._watch(page)
        self._opened.append(page)

    def _watch(self, page: Page) -> None:
        if page in self._watched:
            return
        self._watched.append(page)
        page.on("console", self._on_console)
        page.on("pageerror", lambda e: self._console.append(str(e)))
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)
        page.on("dialog", self._on_dialog)

    def _follow_new_window(self) -> None:
        """Move to the newest window the site opened, as a person would; remember the
        one it came from."""
        fresh = [p for p in self._opened if not p.is_closed() and p is not self._page]
        self._opened.clear()
        if not fresh or self._page is None:
            return
        if not self._page.is_closed():
            self._behind.append(self._page)
        page = self._page = fresh[-1]
        with contextlib.suppress(PlaywrightError):
            page.wait_for_load_state("domcontentloaded", timeout=10_000)
        with contextlib.suppress(PlaywrightError):
            page.wait_for_load_state("load", timeout=5_000)
        self._window_note = (
            "A new browser window opened and Sentinel moved to it (like a person would). "
            "When it closes, Sentinel goes back to the window it came from."
        )

    def _back_to_window(self) -> bool:
        """The window on screen closed (it closed itself after a confirm, or was closed
        by browser_windows): go back to the one before it. False if none is left."""
        left = [p for p in self._behind if not p.is_closed()]
        if not left and self._context is not None:
            with contextlib.suppress(PlaywrightError):
                left = [p for p in self._context.pages if not p.is_closed()]
        if not left:
            return False
        self._page = left[-1]
        self._behind = left[:-1]
        self._window_note = "That window closed; Sentinel is back in the window before it."
        return True

    def window_list(self) -> list[Page]:
        if self._context is None:
            return []
        with contextlib.suppress(PlaywrightError):
            return [p for p in self._context.pages if not p.is_closed()]
        return []

    def _window_names(self, current: Page) -> list[str]:
        names: list[str] = []
        for i, p in enumerate(self.window_list(), 1):
            title = ""
            with contextlib.suppress(PlaywrightError):
                title = p.title()
            mark = " (this one)" if p is current else ""
            names.append(f"{i}. '{title or p.url}'{mark}")
        return names

    def switch_window(self, number: int) -> PageState:
        """Look at open window ``number`` (1 = the first one opened)."""
        current = self._ensure()
        pages = self.window_list()
        if not 1 <= number <= len(pages):
            raise UnknownElementError(f"There is no window {number}; {len(pages)} are open.")
        page = pages[number - 1]
        if page is not current:
            self._behind = [p for p in self._behind if p is not page] + [current]
            self._watch(page)
            self._page = page
            with contextlib.suppress(PlaywrightError):
                page.bring_to_front()
        return self._state(action=f"switched to window {number}")

    def close_window(self) -> PageState:
        """Close the window on screen and go back to the one before it."""
        page = self._ensure()
        if len(self.window_list()) <= 1:
            raise ClickBlockedError("This is the only window open; it stays open.")
        with contextlib.suppress(PlaywrightError):
            page.close()
        return self._state(action="closed the window")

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
        self._opened = [p for p in self._opened if p is not page]  # ours, not the site's
        self._watch(page)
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
            # "Delete this record?" after a click nobody allowed as risky: say no (ADR-024),
            # and remember it, so clicking the same element again asks a person (ADR-028).
            if self._acting is not None:
                self._confirms[self._acting] = dialog.message
            self._dialogs.append(
                f"confirm: '{dialog.message}' (dismissed: it {risk[1]}; a person must allow "
                "it. Click the same button again to ask them)"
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
        self._follow_new_window()
        page = self._ensure()
        if self._window_note:
            action = f"{action}. {self._window_note}" if action else self._window_note
            self._window_note = ""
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
            windows=self._window_names(page),
            action=action,
        )
        self._acting = None
        self._console.clear()
        self._failed.clear()
        self._broken.clear()
        self._api.clear()
        self._dialogs.clear()
        self._last = state
        return state

    def _read_page(self, page: Page) -> tuple[list[dict[str, Any]], str]:
        """Tag elements and read the text. A click that starts a navigation can destroy
        the page mid-read: wait for the new page and read again. Pages drawn by script
        (single-page apps) can be empty for a moment after loading: wait for them."""
        raw: list[dict[str, Any]] = []
        text = ""
        for attempt in range(6):
            try:
                page.wait_for_load_state("domcontentloaded")
                raw = page.evaluate(_TAG_ELEMENTS_JS, {"start": 0, "limit": MAX_ELEMENTS})
                raw += self._read_frames(page, len(raw))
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

    def _read_frames(self, page: Page, start: int) -> list[dict[str, Any]]:
        """Elements inside visible iframes (payment forms, embedded editors, chat
        widgets), numbered on from the page's own. Each frame is read on its own, so one
        that will not answer does not stop the rest."""
        self._frames = {}
        found: list[dict[str, Any]] = []
        for frame in page.frames[1:]:
            room = MAX_ELEMENTS - start - len(found)
            if room <= 0:
                break
            try:
                holder = frame.frame_element()
                if not holder.is_visible():
                    continue
                name = (
                    holder.get_attribute("title")
                    or holder.get_attribute("name")
                    or holder.get_attribute("id")
                    or frame.url[:60]
                )
                items: list[dict[str, Any]] = frame.evaluate(
                    _TAG_ELEMENTS_JS, {"start": start + len(found), "limit": room}
                )
            except PlaywrightError:
                continue
            for item in items:
                item["frame"] = name
                self._frames[str(item["id"])] = frame
            found += items
        return found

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

    def _target(self, element_id: str) -> tuple[Page, Locator, str]:
        """Check the ID belongs to the page on screen; return (page, locator, description)."""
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
        self._acting = self._key(el)
        return page, self._locator(page, element_id), f"{el.describe()} {where}"

    def _settle(self, page: Page) -> None:
        """Give the page a moment to react. The window may have closed itself (an
        approval popup after its button): then there is nothing to wait for."""
        if page.is_closed():
            return
        try:
            page.wait_for_timeout(300)
        except PlaywrightError:
            if not page.is_closed():
                raise

    def click(self, element_id: str) -> PageState:
        page, loc, desc = self._target(element_id)
        before = page.url
        try:
            loc.click(timeout=10_000)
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
                cover = _covered_by(str(exc))
                if cover:
                    raise ClickBlockedError(
                        f"{element_id} cannot be clicked: {cover} lies on top of it (a popup, "
                        "banner or overlay). Deal with that first: pick from it, close it "
                        "with its own close or Cancel button, or press Escape."
                    ) from exc
                if "Timeout" in str(exc):
                    raise ClickBlockedError(
                        f"{element_id} did not respond to the click within 10 s (covered, "
                        "disabled or not ready). Call browser_read to see the page now, then "
                        "try another element; do not click it again the same way."
                    ) from exc
                raise
        self._settle(page)
        if page.url != before and not page.is_closed():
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
        page, loc, desc = self._target(element_id)
        loc.dblclick(timeout=10_000)
        self._settle(page)
        return self._state(action=f"double-clicked {desc}")

    def hover(self, element_id: str) -> PageState:
        page, loc, desc = self._target(element_id)
        loc.hover(timeout=10_000)
        self._settle(page)
        return self._state(action=f"hovered over {desc}")

    def fill(self, element_id: str, text: str, *, shown_as: str = "") -> PageState:
        """``shown_as`` names what was typed instead of showing it ("the saved password")."""
        page, loc, desc = self._target(element_id)
        shown = shown_as or repr(text)
        try:
            loc.fill(text, timeout=10_000)
        except PlaywrightError as exc:
            if "not an <input>" not in str(exc) or shown_as:
                raise
            # A custom dropdown or combobox button: open it and type, as a person would
            # (many of them search or jump as you type).
            loc.click(timeout=10_000)
            self._settle(page)
            page.keyboard.type(text, delay=30)
            self._settle(page)
            return self._state(
                action=f"{desc} is not a text box: clicked it and typed {shown} on the "
                "keyboard. If a list opened, click the matching item (in open popup)"
            )
        return self._state(action=f"typed {shown} into {desc}")

    def select(self, element_id: str, option: str) -> PageState:
        page, loc, desc = self._target(element_id)
        try:
            loc.select_option(label=option, timeout=5_000)
        except PlaywrightError:
            loc.select_option(value=option, timeout=5_000)
        self._settle(page)
        return self._state(action=f"selected {option!r} in {desc}")

    def drag(self, source_id: str, target_id: str | None, dx: int = 0, dy: int = 0) -> PageState:
        page, src, desc = self._target(source_id)
        if target_id:
            _, dst, tdesc = self._target(target_id)
            src.drag_to(dst, timeout=10_000)
            action = f"dragged {desc} onto {tdesc}"
        else:
            box = src.bounding_box()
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
            page, loc, desc = self._target(element_id)
            loc.scroll_into_view_if_needed(timeout=10_000)
            action = f"scrolled to {desc}"
        else:
            page.mouse.wheel(0, dy)
            action = f"scrolled the page by {dy} pixels"
        self._settle(page)
        return self._state(action=action)

    def upload(self, element_id: str, files: list[Path]) -> PageState:
        page, loc, desc = self._target(element_id)
        loc.set_input_files([str(f) for f in files], timeout=10_000)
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
