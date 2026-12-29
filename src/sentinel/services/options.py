"""What each numbered option does and how much it is, in the same words every time (ADR-050).

An option has three parts: a short name, one plain sentence on what it does or why it is
offered, and its size (cases, bugs, pages, minutes). The size comes only from the records or
from a fixed limit; when neither says, there is none. The time is what earlier runs took.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import datetime

from pydantic import BaseModel

from sentinel.history.cases import CaseRun
from sentinel.history.store import TaskRecord
from sentinel.services.investigate import MAX_MINUTES, MAX_PAGES


class Counts(BaseModel):
    """What the records hold, for the size of an option."""

    cases: int = 0
    approved: int = 0
    bugs: int = 0
    unchecked: int = 0
    workflows: int = 0
    menu_left: int = 0
    steps: dict[str, int] = {}  # steps of each case, by its id
    case_minutes: float = 0.0  # what one case took so far; 0 = never run
    suite_cases: int = 0  # cases in the suite the option names
    max_steps: int = 0  # limit of one chat task
    max_cases: int = 0  # limit of one round of writing cases
    looks_only: bool = False  # a live site


def case_minutes(runs: Sequence[CaseRun], tasks: Mapping[str, TaskRecord]) -> float:
    """The usual minutes for one case; 0 with fewer than 3 runs, too few to tell."""
    took: list[float] = []
    for run in runs[-50:]:
        task = tasks.get(run.task_id)
        if task is None:
            continue
        start, end = (datetime.fromisoformat(t) for t in (task.created_at, task.updated_at))
        took.append((end - start).total_seconds() / 60)
    return statistics.median(took) if len(took) >= 3 else 0.0


def count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}" if n else ""


def sized(*parts: str) -> str:
    return ", ".join(p for p in parts if p)


_ABOUT = {
    "/run": "I do this on the site step by step and write down what I find.",
    "/plan": "I do the parts of the plan one after another and report at the end.",
    "/investigate": "I open the pages and only look. You get a verdict and the problems.",
    "/qa": "I go through this part and write test cases. I do not run them yet.",
    "/explore": "I go through the menu and write down how each page is used.",
    "/workflows": "How each page I have learned is used, step by step.",
    "/findings": "Every open bug, worst first.",
    "/cases": "Every test case in one table.",
    "/cases steps": "What is clicked and what should happen, case by case.",
    "/status": "What I ran lately and how it ended.",
    "/report": "The report of the latest run, made again.",
    "/summary": "One page about the whole project.",
    "/guide": "What each page is for, how to use it and who can.",
    "/export excel": "The test cases and bugs in an Excel file.",
    "/export word": "The test cases and bugs in a Word file.",
    "/runfile fixed": "I use the better wording and the extra cases from my review.",
    "/runfile asis": "I run your cases word for word, in the order of your file.",
    "/suite show": "Its cases, in the order they run.",
    "/suite export": "The suite and its last results in an Excel file.",
    "/do": "I do every step in the background and tell you if it passed.",
    "/show": "I do every step slowly in a browser window you can see.",
    "/guideme": "You click. I tell you each next step and check the page.",
    "/steps": "You say what is different and I write the steps again.",
    "/site staging": "I click and type only in runs you start.",
    "/site production": "I only look and never change anything.",
    "/site local": "I click and type freely.",
    "/demo": "A small practice site with planted bugs, on this PC.",
    "/login": "You type the user name and a hidden password once.",
    "/browser show": "You watch me work in a browser window.",
    "/browser hide": "I work in the background.",
    "/automation run": "Your own test code does it, with no AI model.",
    "/auto": "I learn, write cases, run them, check again and save, with no more questions.",
    "/auto resume": "I go on with what is left and skip what is done.",
    "/schedule": "The same run by itself, as long as Sentinel is watching.",
    "/import": "I read the file and review the cases. Nothing runs yet.",
}


def explain(command: str, now: Counts) -> tuple[str, str]:
    """(what it does, how much it is) of one option; ("", "") for a plain answer."""
    verb, _, rest = command.strip().partition(" ")
    first = rest.split(" ", 1)[0].lower()
    about = _ABOUT.get(f"{verb} {first}") or _ABOUT.get(verb, "")
    size = ""
    match verb:
        case "/runall" | "/runcases":
            named = rest.replace(",", " ").split()
            n = len(named) or (now.cases if verb == "/runall" else now.approved)
            how = "I only look" if now.looks_only else "I click and type on the site"
            about = f"{how}. This pick is your one yes for the whole run."
            size = sized(count(n, "case"), _time(n, now))
        case "/suite" if first == "run":
            about = "Every case in its saved order, after one yes."
            size = sized(count(now.suite_cases, "case"), _time(now.suite_cases, now))
        case "/recheck":
            if first in ("all", ""):
                about = "I repeat the steps of each bug to see which are real."
                size = sized(count(now.unchecked, "bug"), "1 yes")
            else:
                about = "I repeat the steps that found it to see if it is real."
                size = "1 bug"
        case "/investigate":
            size = f"up to {MAX_PAGES} pages, {MAX_MINUTES} min"
        case "/run":
            size = f"up to {now.max_steps} steps" if now.max_steps else ""
        case "/qa":
            size = f"up to {now.max_cases} cases" if now.max_cases else ""
        case "/explore":
            size = f"{count(now.menu_left, 'menu item')} left" if now.menu_left else ""
        case "/workflows":
            size = count(now.workflows, "page")
        case "/findings":
            size = count(now.bugs, "bug")
        case "/cases":
            size = count(now.cases, "case")
        case "/export":
            size = sized(count(now.cases, "case"), count(now.bugs, "bug"))
        case "/do" | "/show" | "/guideme" | "/steps":
            size = count(now.steps.get(rest.strip().upper(), 0), "step")
        case "/schedule" if first == "1440":
            size = "once a day"
        case _:
            pass
    return about, size


def _time(cases: int, now: Counts) -> str:
    minutes = math.ceil(cases * now.case_minutes)
    return f"about {minutes} min" if minutes else ""
