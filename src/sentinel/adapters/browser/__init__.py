"""Web browser control through Playwright (primary web adapter)."""

from sentinel.adapters.browser.playwright_adapter import (
    BrowserSession,
    Element,
    PageState,
    default_channel,
    print_pdf,
)

__all__ = ["BrowserSession", "Element", "PageState", "default_channel", "print_pdf"]
