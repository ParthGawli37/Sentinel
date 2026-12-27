"""Popups a manual tester meets: a picker drawn as a plain floating panel, list items
that are clickable only through script, a new browser window, a form in an iframe, and a
browser confirm that asks before something risky."""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import Locator

from sentinel.adapters.browser import BrowserSession, Element
from sentinel.adapters.browser.playwright_adapter import ClickBlockedError

# Built the way many single-page apps build them: no roles, no onclick attributes, the
# panel added at the end of <body> while the app behind it stays on screen.
PAGE = """<!DOCTYPE html><html><head><title>Console</title><style>
  .panel { position: fixed; top: 20%; left: 30%; width: 40%; background: #fff;
           border: 1px solid #999; z-index: 1300; padding: 8px; }
  .backdrop { position: fixed; inset: 0; background: rgba(0,0,0,.4); z-index: 1200; }
  .item { padding: 6px; cursor: pointer; }
  .item span { cursor: pointer; }
</style></head><body>
<nav><a href="#home">Home</a> <a href="#reports">Reports</a></nav>
<div id="role" class="item" style="width:160px">Platform Admin</div>
<a id="pop" href="#" target="_blank">Open approval window</a>
<button id="del" aria-label="Clear history">Clear</button>
<iframe id="frame" title="Payment form" style="width:300px;height:80px"
  srcdoc="<button onclick=&quot;parent.document.getElementById('out').textContent='framed'&quot;
          >Pay later</button>"></iframe>
<p id="out">idle</p>
<script>
  const out = document.getElementById('out');
  document.getElementById('role').addEventListener('click', () => {
    const back = document.createElement('div');
    back.className = 'backdrop';
    const panel = document.createElement('div');
    panel.className = 'panel';
    panel.innerHTML = '<h3>Choose a society</h3>' +
      ['Green Park', 'Lake View', 'Sunrise Towers'].map(
        n => '<div class="item"><span>' + n + '</span></div>').join('');
    panel.querySelectorAll('.item').forEach(i => i.addEventListener('click', () => {
      out.textContent = 'society: ' + i.innerText; back.remove(); panel.remove();
    }));
    document.body.append(back, panel);
  });
  document.getElementById('pop').addEventListener('click', (ev) => {
    ev.preventDefault();
    const w = window.open('', 'approve', 'width=400,height=300');
    w.document.write('<title>Approve</title><button id="ok">Approve request</button>');
    w.document.getElementById('ok').addEventListener('click', () => {
      out.textContent = 'approved'; w.close();
    });
  });
  document.getElementById('del').addEventListener('click', () => {
    out.textContent = confirm('Delete all history?') ? 'deleted' : 'kept';
  });
</script></body></html>"""


def _by(elements: list[Element], label: str) -> Element:
    return next(e for e in elements if e.label == label)


@pytest.fixture
def page_url(tmp_path: Path) -> str:
    f = tmp_path / "console.html"
    f.write_text(PAGE, encoding="utf-8")
    return f.as_uri()


@pytest.fixture
def slow_file_url() -> Iterator[str]:
    """A site whose file takes a second to start downloading."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            file = self.path == "/report.txt"
            if file:
                time.sleep(1)
            body = b"hello report" if file else b'<a href="report.txt" download>Download report</a>'
            self.send_response(200)
            self.send_header("Content-Type", "text/plain" if file else "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def test_picker_in_a_plain_floating_panel(session: BrowserSession, page_url: str) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Platform Admin").id)
    green = _by(s.elements, "Green Park")
    assert green.popup, s.summary()
    assert s.elements[0].popup  # the open panel is listed first
    assert "is open" in s.summary()
    # the inner <span> is not listed again on top of its clickable row
    assert sum(e.label == "Green Park" for e in s.elements) == 1
    s = session.click(green.id)
    assert "society: Green Park" in s.text
    assert not any(e.popup for e in s.elements)


def test_new_window_is_followed_and_left_when_it_closes(
    session: BrowserSession, page_url: str
) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Open approval window").id)
    assert s.title == "Approve", s.summary()
    assert "new browser window" in s.action
    s = session.click(_by(s.elements, "Approve request").id)
    assert s.title == "Console", s.summary()
    assert "approved" in s.text
    assert "closed" in s.action


@pytest.mark.parametrize("double", [False, True])
def test_a_window_that_closes_during_the_click(
    session: BrowserSession, page_url: str, monkeypatch: pytest.MonkeyPatch, double: bool
) -> None:
    """The window is sometimes gone before the browser has answered the click: still a
    click that worked, not an error. The second try on the closed window raises here what
    the browser raises then."""
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Open approval window").id)
    ok = _by(s.elements, "Approve request").id
    click = Locator.click

    def gone(self: Locator, **_kw: object) -> None:
        for _ in range(2):
            click(self, timeout=5_000)

    monkeypatch.setattr(Locator, "dblclick" if double else "click", gone)
    s = session.double_click(ok) if double else session.click(ok)
    assert s.title == "Console" and "approved" in s.text
    assert "closed" in s.action


def test_a_slow_download_is_waited_for(session: BrowserSession, slow_file_url: str) -> None:
    s = session.goto(slow_file_url)
    s = session.click(_by(s.elements, "Download report").id)
    assert s.downloads and "'report.txt' (12 bytes)" in s.downloads[0]


def test_buttons_inside_an_iframe(session: BrowserSession, page_url: str) -> None:
    s = session.goto(page_url)
    pay = _by(s.elements, "Pay later")
    assert pay.frame == "Payment form"
    assert "in frame 'Payment form'" in pay.describe()
    assert "framed" in session.click(pay.id).text


def test_risky_confirm_is_remembered_for_the_next_click(
    session: BrowserSession, page_url: str
) -> None:
    s = session.goto(page_url)
    clear = _by(s.elements, "Clear history")
    s = session.click(clear.id)
    assert "kept" in s.text and "dismissed" in s.dialogs[0]
    assert session.confirm_text(clear.id) == "Delete all history?"
    s = session.read()
    clear = _by(s.elements, "Clear history")
    session.risky_allowed = True  # what the pipeline does once a person allowed it
    try:
        assert "deleted" in session.click(clear.id).text
    finally:
        session.risky_allowed = False


def test_switch_between_and_close_windows(session: BrowserSession, page_url: str) -> None:
    s = session.goto(page_url)
    s = session.click(_by(s.elements, "Open approval window").id)
    assert len(s.windows) == 2 and "(this one)" in s.windows[1]
    assert "Open browser windows" in s.summary()
    s = session.switch_window(1)
    assert s.title == "Console" and "(this one)" in s.windows[0]
    s = session.switch_window(2)
    assert s.title == "Approve"
    s = session.close_window()
    assert s.title == "Console" and len(s.windows) == 1
    with pytest.raises(ClickBlockedError, match="only window"):
        session.close_window()


# Controls from qaplayground.dev-style mini apps, rebuilt offline.
WIDGETS = """<!DOCTYPE html><html><head><title>Widgets</title><style>
  .rate input { display: none; }
  .rate label { display: inline-block; width: 20px; height: 20px; cursor: pointer; }
  #file-input { display: none; }
  .ctx { position: absolute; display: none; }
  .ctx li { cursor: pointer; }
  .sub { pointer-events: none; opacity: .99; }
  .share:hover .sub { pointer-events: auto; }
  .field { margin: 4px; }
</style></head><body>
<div class="rate">
  <input type="radio" name="rate" id="star-1"><input type="radio" name="rate" id="star-2">
  <label for="star-1" class="fas fa-star"></label><label for="star-2" class="fas fa-star"></label>
</div>
<input type="file" id="file-input" onchange="out.textContent = this.files[0].name">
<label for="file-input">Select Image File</label>
<ul><li>node <i class="uit uit-multiply"
  style="cursor:pointer;display:inline-block;width:10px;height:10px"
  onclick="this.parentElement.remove()"></i></li></ul>
<input type="range" min="0" max="100" value="0" aria-label="Rating"
  oninput="out.textContent = 'slider ' + this.value">
<div class="field"><div><label class="oxd-label">User Role</label></div>
  <div><input class="oxd-input"></div></div>
<a href="report.txt" download>Download report</a>
<a href="other.html" target="_blank">Open other page</a>
<div id="host"></div>
<iframe title="Inner" srcdoc="<p>Frame says hello</p>" style="width:200px;height:40px"></iframe>
<ul class="ctx" id="ctx">
  <li onclick="out.textContent='Preview'">Preview</li>
  <li class="share"><span>Share</span>
    <ul class="sub"><li onclick="out.textContent='Twitter'">Twitter</li></ul></li>
</ul>
<p id="out">idle</p>
<script>
  document.addEventListener('contextmenu', (ev) => {
    ev.preventDefault();
    const m = document.getElementById('ctx');
    m.style.display = 'block'; m.style.left = ev.pageX + 'px'; m.style.top = ev.pageY + 'px';
  });
  document.getElementById('host').attachShadow({mode: 'open'}).innerHTML =
    '<style>p{color:red}</style><p>Progress 95%</p>';
</script></body></html>"""


@pytest.fixture
def widgets_url(tmp_path: Path) -> Iterator[str]:
    (tmp_path / "widgets.html").write_text(WIDGETS, encoding="utf-8")
    (tmp_path / "report.txt").write_text("hello report", encoding="utf-8")
    (tmp_path / "other.html").write_text("<title>Other</title><p>Other page</p>", "utf-8")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/widgets.html"
    server.shutdown()


def test_hidden_inputs_icons_and_field_labels(
    session: BrowserSession, widgets_url: str, tmp_path: Path
) -> None:
    s = session.goto(widgets_url)
    star = _by(s.elements, "star-2")
    assert star.stand_in and "(click its label)" in star.describe()
    session.click(star.id)
    assert session.read().text  # page still fine
    page = session._page  # pyright: ignore[reportPrivateUsage]
    assert page is not None and page.is_checked("#star-2")

    s = session.read()
    picker = _by(s.elements, "Select Image File")
    assert "(file picker)" in picker.describe()
    pic = tmp_path / "pic.png"
    pic.write_bytes(b"png")
    assert "pic.png" in session.upload(picker.id, [pic]).text

    s = session.read()
    remove = _by(s.elements, "multiply icon (next to 'node')")
    assert "node" not in session.click(remove.id).text.split("idle")[0]
    s = session.read()
    assert any(e.label == "User Role" and e.tag == "input" for e in s.elements)


def test_slider_download_frame_and_shadow_text(session: BrowserSession, widgets_url: str) -> None:
    s = session.goto(widgets_url)
    assert "[shadow DOM] Progress 95%" in s.text
    assert "[frame 'Inner'] Frame says hello" in s.text
    s = session.fill(_by(s.elements, "Rating").id, "50")
    assert "slider 50" in s.text and "set " in s.action
    s = session.click(_by(s.elements, "Download report").id)
    assert s.downloads and "'report.txt' (12 bytes)" in s.downloads[0]
    assert "Files downloaded" in s.summary()


def test_context_menu_and_its_sub_menu(session: BrowserSession, widgets_url: str) -> None:
    session.goto(widgets_url)
    s = session.right_click(None)
    assert "right-clicked" in s.action
    s = session.click(_by(s.elements, "Twitter").id)
    assert "Twitter" in s.text.split("Frame says")[0] or s.text.endswith("Twitter")
    assert "pointing at the menu" in s.action


def test_target_blank_link_opens_and_is_followed(session: BrowserSession, widgets_url: str) -> None:
    s = session.goto(widgets_url)
    s = session.click(_by(s.elements, "Open other page").id)
    assert s.title == "Other" and "new browser window" in s.action
