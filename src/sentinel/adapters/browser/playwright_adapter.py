"""A single Playwright browser session, driven one action at a time.

Elements are given short IDs (``e1``, ``e2``...) by tagging the DOM with a
``data-sentinel-id`` attribute, so the model can say "click e4" instead of writing
selectors. IDs are refreshed after every action.
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import (
    Browser,
    ConsoleMessage,
    Page,
    Playwright,
    Response,
    sync_playwright,
)
from pydantic import BaseModel, Field

_TAG_ELEMENTS_JS = """
() => {
  const sel = 'a[href], button, input, select, textarea, [role=button], [role=link], [onclick]';
  const out = [];
  let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || style.visibility === 'hidden') continue;
    n += 1;
    const id = 'e' + n;
    el.setAttribute('data-sentinel-id', id);
    const label = (el.getAttribute('aria-label') || el.innerText || el.value ||
                   el.getAttribute('placeholder') || el.getAttribute('name') ||
                   el.getAttribute('title') || '').trim().replace(/\\s+/g, ' ');
    out.push({
      id, tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '',
      label: label.slice(0, 80), href: el.getAttribute('href') || ''
    });
    if (n >= 80) break;
  }
  return out;
}
"""


class Element(BaseModel):
    id: str
    tag: str
    type: str = ""
    label: str = ""
    href: str = ""

    def describe(self) -> str:
        kind = f"{self.tag}[{self.type}]" if self.type else self.tag
        extra = f" -> {self.href}" if self.href else ""
        return f"{self.id}: {kind} '{self.label}'{extra}"


class PageState(BaseModel):
    url: str
    title: str
    status: int | None = None
    text: str = ""
    elements: list[Element] = Field(default_factory=list[Element])
    console_errors: list[str] = Field(default_factory=list[str])
    failed_requests: list[str] = Field(default_factory=list[str])

    def summary(self, max_text: int = 1500) -> str:
        lines = [f"URL: {self.url}", f"Title: {self.title}"]
        if self.status is not None:
            lines.append(f"HTTP status: {self.status}")
        if self.console_errors:
            lines.append("Console errors: " + " | ".join(self.console_errors[:5]))
        if self.failed_requests:
            lines.append("Failed requests: " + " | ".join(self.failed_requests[:5]))
        lines.append("Interactive elements:")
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


class BrowserSession:
    """Lazily starts one browser and page; must be used from a single thread."""

    def __init__(self, *, channel: str | None = None, headless: bool = True) -> None:
        self.channel = channel or default_channel()
        self.headless = headless
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._page: Page | None = None
        self._console: list[str] = []
        self._failed: list[str] = []

    @property
    def current_url(self) -> str:
        return self._page.url if self._page is not None else ""

    def _ensure(self) -> Page:
        if self._page is None:
            self._pw = sync_playwright().start()
            self._browser = _launch(self._pw, self.channel, self.headless)
            context = self._browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            page.on("console", self._on_console)
            page.on("pageerror", lambda e: self._console.append(str(e)))
            page.on("response", self._on_response)
            self._page = page
        return self._page

    def _on_console(self, msg: ConsoleMessage) -> None:
        if msg.type == "error":
            self._console.append(msg.text)

    def _on_response(self, resp: Response) -> None:
        if resp.status >= 400:
            self._failed.append(f"{resp.status} {resp.url}")

    def _state(self, status: int | None = None) -> PageState:
        page = self._ensure()
        page.wait_for_load_state("domcontentloaded")
        raw: list[dict[str, str]] = page.evaluate(_TAG_ELEMENTS_JS)
        text = page.inner_text("body") if page.query_selector("body") else ""
        state = PageState(
            url=page.url,
            title=page.title(),
            status=status,
            text=" ".join(text.split()),
            elements=[Element.model_validate(e) for e in raw],
            console_errors=list(self._console),
            failed_requests=list(self._failed),
        )
        self._console.clear()
        self._failed.clear()
        return state

    def goto(self, url: str) -> PageState:
        page = self._ensure()
        resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        return self._state(resp.status if resp is not None else None)

    def click(self, element_id: str) -> PageState:
        page = self._ensure()
        page.click(f"[data-sentinel-id='{element_id}']", timeout=10_000)
        page.wait_for_timeout(300)
        return self._state()

    def fill(self, element_id: str, text: str) -> PageState:
        page = self._ensure()
        page.fill(f"[data-sentinel-id='{element_id}']", text, timeout=10_000)
        return self._state()

    def press(self, key: str) -> PageState:
        page = self._ensure()
        page.keyboard.press(key)
        page.wait_for_timeout(300)
        return self._state()

    def read(self) -> PageState:
        return self._state()

    def screenshot(self, full_page: bool = False) -> bytes:
        return self._ensure().screenshot(full_page=full_page, type="png")

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
        if self._pw is not None:
            self._pw.stop()
        self._pw = self._browser = self._page = None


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


def _launch(pw: Playwright, channel: str, headless: bool) -> Browser:
    if channel == "chromium":
        return pw.chromium.launch(headless=headless)
    return pw.chromium.launch(headless=headless, channel=channel)
