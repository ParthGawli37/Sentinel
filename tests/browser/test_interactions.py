"""Day 4 browser actions: select, hover, double-click, drag, scroll, upload, dialogs,
Shadow DOM, stale-page checks and the favicon false alarm."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.adapters.browser import BrowserSession, Element
from sentinel.adapters.browser.playwright_adapter import StalePageError, UnknownElementError

PAGE = """<!DOCTYPE html><html><head><title>Playground</title></head><body>
<select id="color" aria-label="Colour"><option>Red</option><option>Blue</option></select>
<button id="hov" aria-label="Hover me" onmouseover="out.textContent='hovered'">H</button>
<button aria-label="Double me" ondblclick="out.textContent='double'">D</button>
<div id="src" draggable="true" aria-label="Drag me" role="button"
     ondragstart="event.dataTransfer.setData('t','x')" style="width:50px;height:50px">S</div>
<div id="dst" aria-label="Drop here" role="button" ondragover="event.preventDefault()"
     ondrop="out.textContent='dropped'" style="width:80px;height:80px">T</div>
<button aria-label="Alert me" onclick="alert('Hello there')">A</button>
<button aria-label="Confirm me"
        onclick="out.textContent = confirm('Sure?') ? 'yes' : 'no'">C</button>
<input type="file" aria-label="Upload" onchange="out.textContent=this.files[0].name">
<div id="host"></div>
<p id="out">idle</p>
<div style="height:3000px"></div><button aria-label="Far away">F</button>
<script>
  const root = document.getElementById('host').attachShadow({mode: 'open'});
  root.innerHTML = '<button aria-label="Shadow button">X</button>';
  root.querySelector('button').onclick = () => { out.textContent = 'shadow'; };
</script></body></html>"""


def _id(elements: list[Element], label: str) -> str:
    return next(e.id for e in elements if e.label == label)


@pytest.fixture
def page_url(tmp_path: Path) -> str:
    f = tmp_path / "play.html"
    f.write_text(PAGE, encoding="utf-8")
    return f.as_uri()


def test_new_actions(session: BrowserSession, page_url: str, tmp_path: Path) -> None:
    s = session.goto(page_url)
    colour = next(e for e in s.elements if e.label.startswith("Red") or e.tag == "select")
    assert colour.options == ["Red", "Blue"] and "options:" in colour.describe()
    s = session.select(colour.id, "Blue")
    assert "selected 'Blue'" in s.action and "Now on page: 'Playground'" in s.summary()
    assert "hovered" in session.hover(_id(s.elements, "Hover me")).text
    assert "double" in session.double_click(_id(s.elements, "Double me")).text
    s = session.read()
    assert "dropped" in session.drag(_id(s.elements, "Drag me"), _id(s.elements, "Drop here")).text
    s = session.drag(_id(s.elements, "Drag me"), None, dx=5, dy=5)
    assert "by (5, 5)" in s.action

    s = session.click(_id(s.elements, "Alert me"))
    assert s.dialogs == ["alert: 'Hello there' (accepted)"]
    session.dialog_action = "dismiss"
    assert "no" in session.click(_id(s.elements, "Confirm me")).text

    shadow = next(e for e in s.elements if e.shadow)
    assert "shadow DOM" in shadow.describe()
    assert "shadow" in session.click(shadow.id).text

    f = tmp_path / "a.txt"
    f.write_text("x")
    s = session.upload(_id(s.elements, "Upload"), [f])
    assert "a.txt" in s.text
    assert "scrolled to" in session.scroll(_id(s.elements, "Far away")).action
    assert "Nothing moved" in session.scroll(None, 200).action  # it is at the end already
    assert "scrolled up 200 pixels" in session.scroll(None, -200).action


def test_wrong_or_stale_ids_are_refused(session: BrowserSession, page_url: str) -> None:
    with pytest.raises(StalePageError):
        session.click("e1")  # nothing read yet
    s = session.goto(page_url)
    with pytest.raises(UnknownElementError, match="not on the current page 'Playground'"):
        session.click("e999")
    session._ensure().evaluate("location.hash = '#moved'")  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(StalePageError, match="Call browser_read"):
        session.click(s.elements[0].id)


def test_missing_favicon_is_not_a_failure(session: BrowserSession, site: str) -> None:
    state = session.goto(site + "/index.html")
    session.read()
    state = session.goto(site + "/index.html")
    assert state.console_errors == [] and state.failed_requests == []


def test_noise_filter() -> None:
    from sentinel.adapters.browser.playwright_adapter import is_noise

    assert is_noise("http://x/favicon.ico") and is_noise("http://x/favicon.ico?v=2")
    assert not is_noise("http://x/images/team.png")


HIDDEN = """<!DOCTYPE html><html><head><title>Menu</title></head><body>
<div aria-hidden="true"><a href="/all">All Items</a></div>
<nav style="position:absolute; left:-400px; width:300px"><a href="/about">About</a></nav>
<button id="add-to-cart-backpack">Add to cart</button>
<button id="add-to-cart-light">Add to cart</button>
<a id="cart" href="/cart">Cart</a>
</body></html>"""


def test_closed_menus_are_skipped_and_same_labels_get_hints(
    session: BrowserSession, tmp_path: Path
) -> None:
    f = tmp_path / "menu.html"
    f.write_text(HIDDEN, encoding="utf-8")
    state = session.goto(f.as_uri())
    labels = [e.label for e in state.elements]
    assert labels == ["Add to cart", "Add to cart", "Cart"]
    text = state.summary()
    assert "#add-to-cart-backpack" in text and "#add-to-cart-light" in text
    assert "'Cart' -> /cart #cart" not in text  # a hint equal to the label is left out


def test_click_that_navigates_counts_as_done(session: BrowserSession, tmp_path: Path) -> None:
    (tmp_path / "next.html").write_text(
        "<!DOCTYPE html><title>Dashboard</title><h1>Welcome back</h1>", encoding="utf-8"
    )
    start = tmp_path / "start.html"
    start.write_text(
        "<!DOCTYPE html><title>Login</title>"
        "<button aria-label='Log in now' onclick=\"location.href='next.html'\">Go</button>"
        "<button aria-label='Log in later' "
        "onclick=\"setTimeout(() => location.href='next.html', 150)\">Later</button>",
        encoding="utf-8",
    )
    s = session.goto(start.as_uri())
    s = session.click(_id(s.elements, "Log in now"))
    assert s.title == "Dashboard" and "Welcome back" in s.text and s.action.startswith("clicked")
    s = session.goto(start.as_uri())
    s = session.click(_id(s.elements, "Log in later"))
    s = session.read() if s.title != "Dashboard" else s
    assert s.title == "Dashboard"
