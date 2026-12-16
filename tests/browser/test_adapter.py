from sentinel.adapters.browser import BrowserSession, Element


def _id(elements: list[Element], label: str) -> str:
    for e in elements:
        if e.label.lower() == label.lower():
            return e.id
    raise AssertionError(f"no element labelled {label}: {[e.label for e in elements]}")


def test_open_tags_elements_and_reads_text(session: BrowserSession, site: str) -> None:
    state = session.goto(site + "/index.html")
    assert state.status == 200 and state.title == "Bluebird Shop - Home"
    assert "Welcome to Bluebird Shop" in state.text
    assert any(e.label == "Products" for e in state.elements)
    assert "e1:" in state.summary()
    assert session.screenshot().startswith(b"\x89PNG")


def test_missing_page_and_broken_image_are_reported(session: BrowserSession, site: str) -> None:
    assert session.goto(site + "/pricing.html").status == 404
    about = session.goto(site + "/about.html")
    assert any("images/team.png" in f for f in about.failed_requests)


def test_search_bug_shows_a_console_error(session: BrowserSession, site: str) -> None:
    state = session.goto(site + "/products.html")
    state = session.fill(_id(state.elements, "Search products"), "mug")
    state = session.click(_id(state.elements, "Search"))
    assert any("nmae" in e or "toLowerCase" in e for e in state.console_errors)


def test_wrong_password_shows_undefined_and_login_works(session: BrowserSession, site: str) -> None:
    s = session.goto(site + "/login.html")
    s = session.fill(_id(s.elements, "Email"), "demo@example.com")
    s = session.fill(_id(s.elements, "Password"), "wrong")
    s = session.press("Enter")
    assert "undefined" in s.text
    s = session.fill(_id(s.elements, "Password"), "demo123")
    s = session.click(next(e.id for e in s.elements if e.type == "submit"))
    s = session.read()
    assert "logged in as demo@example.com" in s.text


def test_cookies_last_from_one_browser_to_the_next(channel: str, site: str) -> None:
    from urllib.parse import urlsplit

    from sentinel.workspace.keys import MemoryKeyStore
    from sentinel.workspace.logins import SessionCookies

    jar = SessionCookies(MemoryKeyStore(), "demo", [urlsplit(site).hostname or ""])
    first = BrowserSession(channel=channel, cookies=jar)
    first.goto(site + "/index.html")
    first._ensure().evaluate("document.cookie = 'sid=abc123; path=/'")  # type: ignore[attr-defined]
    first.close()
    assert jar.load()[0]["name"] == "sid"
    second = BrowserSession(channel=channel, cookies=jar)
    try:
        second.goto(site + "/index.html")
        assert "sid=abc123" in second._ensure().evaluate("document.cookie")  # type: ignore[attr-defined]
    finally:
        second.close()


def test_an_address_that_does_not_load_leaves_the_browser_on_the_last_page(
    session: BrowserSession, site: str
) -> None:
    import socket

    import pytest

    from sentinel.adapters.browser.playwright_adapter import PageLoadError

    with socket.socket() as sock:  # a port nothing listens on
        sock.bind(("127.0.0.1", 0))
        closed = sock.getsockname()[1]
    session.goto(site + "/index.html")
    with pytest.raises(PageLoadError, match=r"did not load .*Use the links on the page"):
        session.goto(f"http://127.0.0.1:{closed}/nothing-here")
    assert session.current_url.startswith(site)
    assert session.read().title == "Bluebird Shop - Home"


def test_waiting_after_a_login_submit(session: BrowserSession, site: str) -> None:
    import time

    s = session.goto(site + "/login.html")
    s = session.fill(_id(s.elements, "Email"), "demo@example.com")
    s = session.fill(_id(s.elements, "Password"), "demo123")
    before = session.current_url
    session.click(next(e.id for e in s.elements if e.type == "submit"))
    s = session.wait_for_change(before, seconds=5)
    assert s.url != before and "logged in as demo@example.com" in s.text

    # Nothing changes: it gives up after the wait instead of hanging.
    s = session.goto(site + "/index.html")
    started = time.monotonic()
    s = session.wait_for_change(session.current_url, seconds=1)
    assert time.monotonic() - started < 4 and "index.html" in s.url
