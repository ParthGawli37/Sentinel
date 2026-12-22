"""ADR-035: a society picker drawn the way Radix + cmdk draw it. When it is open the rest
of the page takes no clicks; its items keep moving (an animation); one is greyed out."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from sentinel.adapters.browser import BrowserSession, Element
from sentinel.adapters.browser.playwright_adapter import ClickBlockedError

PAGE = """<!DOCTYPE html><html><head><title>Billing</title><style>
  @keyframes wiggle { from { transform: translateX(0) } to { transform: translateX(3px) } }
  .wrap { position: fixed; top: 60px; left: 20px; z-index: 50; pointer-events: auto;
          background: #fff; border: 1px solid #999; padding: 6px; }
  [cmdk-item] { padding: 6px; cursor: pointer; animation: wiggle .2s infinite alternate; }
  [cmdk-item][data-disabled="true"] { color: #aaa; animation: none; }
</style></head><body>
<button id="radix-r0" aria-expanded="false" aria-haspopup="dialog">Select society</button>
<nav><a href="#income">Income</a> <a href="#reports">Reports</a></nav>
<p id="out">none</p>
<script>
  const trigger = document.getElementById('radix-r0');
  const out = document.getElementById('out');
  trigger.addEventListener('click', () => {
    if (trigger.getAttribute('aria-expanded') === 'true') return;
    trigger.setAttribute('aria-expanded', 'true');
    document.body.style.pointerEvents = 'none';
    const wrap = document.createElement('div');
    wrap.setAttribute('data-radix-popper-content-wrapper', '');
    wrap.className = 'wrap';
    wrap.innerHTML = '<div cmdk-root><input cmdk-input placeholder="Search society">' +
      '<div cmdk-item role="option" data-disabled="true" aria-disabled="true">Loading</div>' +
      ['Green Park', 'Lake View'].map(n =>
        '<div cmdk-item role="option" data-disabled="false">' + n + '</div>').join('') +
      '</div>';
    wrap.querySelector('input').addEventListener('input', e => {
      out.textContent = 'search: ' + e.target.value;
    });
    wrap.querySelectorAll('[cmdk-item]').forEach(i => i.addEventListener('click', () => {
      if (i.getAttribute('data-disabled') === 'true') return;
      out.textContent = 'society: ' + i.innerText;
      wrap.remove(); document.body.style.pointerEvents = '';
      trigger.setAttribute('aria-expanded', 'false');
    }));
    document.body.append(wrap);
    wrap.querySelector('input').focus();
  });
</script></body></html>"""


def _by(elements: list[Element], label: str) -> Element:
    return next(e for e in elements if e.label == label)


@pytest.fixture
def page_url(tmp_path: Path) -> str:
    f = tmp_path / "billing.html"
    f.write_text(PAGE, encoding="utf-8")
    return f.as_uri()


def test_greyed_out_item_is_refused_at_once_with_the_reason(
    session: BrowserSession, page_url: str
) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Select society").id)
    loading = _by(s.elements, "Loading")
    assert loading.popup and loading.disabled
    assert "(disabled: cannot be used now)" in loading.describe()
    started = time.monotonic()
    with pytest.raises(ClickBlockedError, match="is disabled"):
        session.click(loading.id)
    assert time.monotonic() - started < 5


def test_moving_item_in_a_blocking_popup_is_clicked_at_its_place(
    session: BrowserSession, page_url: str
) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Select society").id)
    s = session.click(_by(s.elements, "Lake View").id)
    assert "society: Lake View" in s.text, s.summary()
    assert "clicked at its place" in s.action


def test_typing_into_the_open_picker_goes_into_its_search_box(
    session: BrowserSession, page_url: str
) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Select society").id)
    trigger = _by(s.elements, "Select society")
    s = session.fill(trigger.id, "Green")
    assert "search: Green" in s.text, s.summary()
    started = time.monotonic()
    s = session.fill(trigger.id, " Park")  # still open: no click on the blocked button
    assert time.monotonic() - started < 5 and "search: Green Park" in s.text


def test_page_behind_an_open_popup_says_why(session: BrowserSession, page_url: str) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Select society").id)
    with pytest.raises(ClickBlockedError, match="popup"):
        session.click(_by(s.elements, "Reports").id)


LATE = """<!DOCTYPE html><html><head><title>App</title><style>
  header { position: fixed; top: 0; left: 240px; right: 0; height: 48px; z-index: 40;
           background: #eee; }
  .wrap { position: fixed; top: 60px; left: 20px; z-index: 50; background: #fff; }
</style></head><body>
<header><button>Toggle sidebar</button><button>Notifications</button></header>
<main style="margin-top: 60px">
<button id="t" aria-expanded="false">Select society</button><p id="out">none</p></main>
<script>
  document.getElementById('t').addEventListener('click', () => {
    const main = document.querySelector('main');
    document.querySelector('header').setAttribute('aria-hidden', 'true');
    const wrap = document.createElement('div');
    wrap.setAttribute('data-radix-popper-content-wrapper', '');
    wrap.className = 'wrap';
    wrap.innerHTML = '<div role="menu"><input placeholder="Search societies"></div>';
    document.body.append(wrap);
    setTimeout(() => {  // the list comes from the server a moment later
      const menu = wrap.querySelector('[role=menu]');
      for (const n of ['Smoke Society', 'Green Acres']) {
        const i = document.createElement('div');
        i.setAttribute('role', 'menuitem'); i.textContent = n;
        i.addEventListener('click', () => { document.getElementById('out').textContent = n;
                                             wrap.remove(); });
        menu.append(i);
      }
    }, 1500);
  });
</script></body></html>"""


def test_a_list_that_loads_after_the_popup_opens_is_waited_for(
    session: BrowserSession, tmp_path: Path
) -> None:
    f = tmp_path / "late.html"
    f.write_text(LATE, encoding="utf-8")
    s = session.goto(f.as_uri())
    assert not _by(s.elements, "Toggle sidebar").popup  # the site's top bar is not a popup
    s = session.click(_by(s.elements, "Select society").id)
    smoke = _by(s.elements, "Smoke Society")
    assert smoke.popup
    assert not any(e.label == "Notifications" for e in s.elements)  # hidden behind the popup
    s = session.click(smoke.id)
    assert "Smoke Society" in s.text
