"""28 Dec: on an app with a side menu, Sentinel scrolled the menu and never saw the table."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from sentinel.adapters.browser.playwright_adapter import BrowserSession
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.services import build_services

ICON = '<span class="material-icons">{}</span>'
MENU = "".join(f'<a href="/m{i}">{ICON.format("percent")} Module {i}</a>' for i in range(170))
ROWS = "".join(f"<tr><td>Member {i}</td><td>{i}00</td><td>Open</td></tr>" for i in range(200))
PAGE = f"""<title>App</title><style>.material-icons{{font-family:'Material Icons'}}
body{{margin:0;display:flex;height:100vh}} nav{{width:220px;overflow:auto}} nav a{{display:block}}
main{{flex:1;overflow:auto}}</style><nav>{MENU}</nav><main><h1>Deposits</h1>
<button>{ICON.format("add_business")} Onboard {ICON.format("chevron_right")} Society
{ICON.format("expand_more")}</button><button>{ICON.format("delete")}</button>
<p class="error">Name is required</p>
<table><tr><th>Member</th><th>Amount</th><th>Status</th></tr>{ROWS}</table></main>"""


@pytest.fixture
def url(tmp_path: Path) -> str:
    (tmp_path / "p.html").write_text(PAGE, encoding="utf-8")
    return (tmp_path / "p.html").as_uri()


def test_the_page_comes_before_its_menu(session: BrowserSession, url: str) -> None:
    seen = session.goto(url).summary()
    assert "Member 3 | 300 | Open" in seen and "Name is required" in seen
    assert seen.index("Name is required") < seen.index("Module 0")
    assert "more characters further down" in seen


def test_scrolling_moves_the_content_and_says_when_it_ends(
    session: BrowserSession, url: str
) -> None:
    session.goto(url)
    seen = ""
    for _ in range(20):
        state = session.scroll()
        if "Nothing moved" in state.action:
            break
        seen += state.in_view
    else:
        raise AssertionError("the end was never noticed")
    assert "Member 60 " in seen and "Member 199 " in seen


def test_icon_words_are_not_part_of_a_name(session: BrowserSession, url: str) -> None:
    labels = [e.label for e in session.goto(url).elements]
    assert "Onboard Society" in labels and "Module 7" in labels
    assert any(x.startswith("delete icon") for x in labels)
    assert not any("expand_more" in x or "add_business" in x for x in labels)


def test_closing_a_browser_that_is_already_gone_is_quiet(channel: str, url: str) -> None:
    session = BrowserSession(channel=channel)
    session.goto(url)
    assert session._browser is not None
    session._browser.close()
    began = time.monotonic()
    session.close()
    assert time.monotonic() - began < 10


LONG = "<title>Long</title><main>" + "<p>line</p>" * 150 + "<button>Save</button></main>"


def test_a_run_stops_scrolling_at_the_end_and_its_replay_skips_what_missed(
    tmp_path: Path, channel: str, pages: tuple[Path, str]
) -> None:
    root, url = pages
    (root / "index.html").write_text(LONG, encoding="utf-8")
    services = build_services(tmp_path / "home", {"SENTINEL_BROWSER": channel})
    services.demo.server(port=0)
    services.projects.add_target("demo-site", name="demo", url=url, env=EnvClass.LOCAL)
    down = call("browser_scroll", dy=20000)
    llm = FakeLLM(
        [
            "1. Look",
            call("browser_open", url=url + "/index.html"),
            call("browser_click", element="e77", label="Save", why="save it"),
            *[down] * 5,
            call("browser_click", element="e1", label="Save", why="save it"),
            call("finish", summary="Read.", passed=True),
        ]
    )
    services.tasks._llm = lambda _s: llm  # type: ignore[attr-defined]
    services.tasks._planner = None  # type: ignore[attr-defined]
    run = services.tasks.run(
        "demo-site", "Read it", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    told = [m.content for m in llm.requests[-1] if m.role == "tool"]
    assert "scrolled down" in told[2] and "Nothing moved" in told[3]
    assert "Not run by Sentinel" in told[5] and "Not run by Sentinel" in told[6]
    again = services.tasks.replay(
        "demo-site", run.task_id, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert again.completed, again.summary


PICKER = """<title>R</title><header><button>{0}</button></header>
<main><h1>Reports</h1></main><script>fetch('/api/report')</script>"""


def test_a_refused_request_points_at_the_picker_nobody_used(
    session: BrowserSession, pages: tuple[Path, str]
) -> None:
    root, url = pages
    for label, told in (("Admin Select company", True), ("Admin Company B", False)):
        (root / "index.html").write_text(PICKER.format(label), encoding="utf-8")
        seen = session.goto(url + "/index.html").summary()
        time.sleep(0.3)
        seen += session.read().summary()  # wherever the answer came in
        assert "404" in seen and (f"nothing is chosen yet in '{label}'" in seen) is told
