"""The test plan: what was agreed while talking, laid out as a professional document (ADR-049).

Facts come from the notes, numbers from the test records. What nobody said is written as
"To be confirmed", never filled in. Follows the kind of structure ISO/IEC/IEEE 29119-3 gives
a test plan, shortened for a small team.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.history.discussion import DocumentVersion, TalkNote, Topic
from sentinel.reporting.qa_docs import TO_CONFIRM, QaDocData
from sentinel.reporting.word_page import WordPage

TEST_PLAN = "test plan"
TEMPLATE = "test-plan.docx"
_SUGGESTED = f"Suggested, {TO_CONFIRM.lower()}: "

# "Friday" means nothing to a reader next month, so the day it was said goes with it.
_RELATIVE = re.compile(
    r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\b(?:today|tonight|tomorrow|soon)\b|"
    r"\b(?:this|next|coming|end\s+of)\s+(?:the\s+)?(?:week|month|sprint|year)\b|"
    r"\bin\s+(?:\w+\s+)?(?:days?|weeks?|months?)\b",
    re.IGNORECASE,
)
DEFAULT_APPROACH = [
    "The areas with the highest risk are tested first and most deeply.",
    "Each area gets positive cases (normal use), negative cases (wrong or missing input, "
    "no permission) and boundary values.",
    "Every bug found is tried again before it is reported, with screenshots as evidence.",
    "After a fix, the bug is tested again together with the areas closest to it.",
]
DEFAULT_RISK = "Tested first, with positive, negative and boundary cases."


class PlanText(BaseModel):
    """The worded parts, already checked against the notes and records."""

    purpose: list[str] = []
    approach: list[str] = []
    risks: dict[int, str] = {}  # note id -> how testing handles that risk
    sources: list[str] = []  # web pages used for method


class PlanTarget(BaseModel):
    url: str
    kind: str  # "staging", "production", ...


def said_on(note: TalkNote) -> str:
    day = datetime.fromisoformat(note.created_at).astimezone()
    return f"{day.day} {day:%b %Y}"


def _text(note: TalkNote) -> str:
    text = note.text[:1].upper() + note.text[1:]
    return f"{text} (said on {said_on(note)})" if _RELATIVE.search(text) else text


def build_test_plan(
    records: QaDocData,
    notes: list[TalkNote],
    text: PlanText,
    targets: list[PlanTarget],
    versions: list[DocumentVersion],
) -> tuple[QaDocData, list[str]]:
    """The filled fields and rows, and the names of what is still to be confirmed.
    ``versions``: earlier ones and, last, the one being written."""
    missing: list[str] = []
    open_points: list[dict[str, str]] = []

    def rows(topic: Topic, name: str, suggest: str = "") -> list[dict[str, str]]:
        found = [
            {"text": _text(n), "source": f"Discussion, {said_on(n)}"}
            for n in notes
            if n.topic is topic
        ]
        if found:
            return found
        missing.append(name)
        open_points.append({"text": name[:1].upper() + name[1:]})
        return [{"text": _SUGGESTED + suggest if suggest else TO_CONFIRM, "source": "-"}]

    in_scope = rows(Topic.IN_SCOPE, "what is in scope")
    out_of_scope = rows(Topic.OUT_OF_SCOPE, "what is not in scope")
    risks = [
        {"risk": r["text"], "source": r["source"], "handling": handling}
        for r, handling in zip(
            rows(Topic.RISK, "the biggest risks"),
            [text.risks.get(n.id, DEFAULT_RISK) for n in notes if n.topic is Topic.RISK]
            or [TO_CONFIRM],
            strict=True,
        )
    ]
    entry = rows(
        Topic.ENTRY,
        "what must be ready before testing starts",
        "the build is on the test site, test logins work, and the test cases are reviewed",
    )
    exits = rows(Topic.EXIT, "what must pass before release")
    environment = [
        {"text": f"{t.url} ({t.kind})", "source": "Project settings"} for t in targets
    ] + [
        {**r, "text": f"Browsers and devices: {TO_CONFIRM.lower()}"}
        if r["text"] == TO_CONFIRM
        else r
        for r in rows(Topic.ENVIRONMENT, "browsers and devices to test on")
    ]
    data = rows(Topic.DATA, "test data")
    schedule = rows(Topic.SCHEDULE, "dates")
    testers = rows(Topic.TESTER, "who tests")
    approvers = rows(Topic.APPROVER, "who approves this plan")
    people = [{"role": "Testing", "name": r["text"]} for r in testers]
    people += [{"role": "Approval", "name": r["text"]} for r in approvers]

    now = versions[-1]
    day = datetime.fromisoformat(now.created_at).astimezone()
    project = records.fields["project"]
    fields = {
        **records.fields,
        "doc_id": f"TP-{project.upper()}",
        "version": f"{now.version}.0",
        "date": f"{day:%Y-%m-%d}",
        "approver": "; ".join(r["text"] for r in approvers),
        "status_line": "Draft for review",
    }
    tables = {
        "rev": [
            {
                "version": f"{v.version}.0",
                "date": f"{datetime.fromisoformat(v.created_at).astimezone():%Y-%m-%d}",
                "change": v.change,
            }
            for v in versions
        ],
        "purpose": [{"text": t} for t in text.purpose]
        or [{"text": f"This plan describes how {project} will be tested before release."}],
        "approach": [{"text": t} for t in text.approach or DEFAULT_APPROACH],
        "scope": in_scope,
        "notscope": out_of_scope,
        "risk": risks,
        "entry": entry,
        "exit": exits,
        "env": environment,
        "data": data,
        "when": schedule,
        "who": people,
        "decision": [
            {"text": _text(n), "source": f"Discussion, {said_on(n)}"}
            for n in notes
            if n.topic is Topic.DECISION
        ]
        or [{"text": "None recorded.", "source": "-"}],
        "bug": [b for b in records.tables["bug"] if b["status"] != "Rejected"]
        or [{"id": "-", "title": "None recorded.", "severity": "-", "status": "-"}],
        "open": open_points or [{"text": "None."}],
        "ref": [{"text": s} for s in text.sources]
        or [{"text": "No outside sources were used for this version."}],
    }
    return QaDocData(fields=fields, tables=tables), missing


def make_template(path: Path) -> Path:
    page = WordPage(landscape=False)
    wide = (5.0, 12.4)
    page.title("Test Plan", "{{project}}", "Document {{doc_id}} · Version {{version}} · {{date}}")
    page.heading("Document control")
    page.key_values(
        [
            ("Document ID", "{{doc_id}}"),
            ("Version", "{{version}}"),
            ("Date", "{{date}}"),
            ("Application", "{{project}}"),
            ("Prepared by", "{{author}}"),
            ("Approver", "{{approver}}"),
            ("Status", "{{status_line}}"),
        ],
        wide,
    )
    page.heading("Revision history", 2)
    page.grid(
        ["Version", "Date", "What changed"],
        ["{{rev.version}}", "{{rev.date}}", "{{rev.change}}"],
        [2.4, 3.0, 12.0],
    )
    page.heading("1. Purpose")
    page.text("{{purpose.text}}")
    page.heading("2. Scope")
    page.heading("2.1 In scope", 2)
    page.grid(["In scope", "Source"], ["{{scope.text}}", "{{scope.source}}"], [12.4, 5.0])
    page.heading("2.2 Not in scope", 2)
    page.grid(["Not in scope", "Source"], ["{{notscope.text}}", "{{notscope.source}}"], [12.4, 5.0])
    page.heading("3. Risks and how testing handles them")
    page.grid(
        ["Risk", "How testing handles it", "Source"],
        ["{{risk.risk}}", "{{risk.handling}}", "{{risk.source}}"],
        [5.7, 7.7, 4.0],
    )
    page.heading("4. Test approach")
    page.text("Proposed by Sentinel, for review:")
    page.bullets("{{approach.text}}")
    page.heading("5. When testing starts and ends")
    page.heading("5.1 Before testing starts", 2)
    page.bullets("{{entry.text}}")
    page.heading("5.2 Before release", 2)
    page.bullets("{{exit.text}}")
    page.heading("6. Test environment and data")
    page.grid(["Environment", "Source"], ["{{env.text}}", "{{env.source}}"], [12.4, 5.0])
    page.text("Test data:")
    page.bullets("{{data.text}}")
    page.heading("7. People")
    page.grid(["Responsibility", "Who"], ["{{who.role}}", "{{who.name}}"], [5.0, 12.4])
    page.heading("8. Schedule")
    page.bullets("{{when.text}}")
    page.heading("9. Where testing stands today")
    page.text("From the test records on {{date}}, for the whole project:")
    page.key_values(
        [
            ("Test cases", "{{n_cases}} ({{n_positive}} positive, {{n_negative}} negative)"),
            ("Run at least once", "{{n_executed}}"),
            ("Latest results", "{{n_pass}} passed, {{n_fail}} failed, {{n_blocked}} blocked"),
        ],
        wide,
    )  # fmt: skip
    page.heading("Open bugs", 2)
    page.grid(
        ["Bug", "Title", "Severity", "Status"],
        ["{{bug.id}}", "{{bug.title}}", "{{bug.severity}}", "{{bug.status}}"],
        [2.4, 9.0, 3.0, 3.0],
    )
    page.heading("10. Decisions")
    page.grid(["Decision", "Source"], ["{{decision.text}}", "{{decision.source}}"], [12.4, 5.0])
    page.heading("11. Open points")
    page.bullets("{{open.text}}")
    page.heading("12. References for the method")
    page.bullets("{{ref.text}}")
    page.heading("Approval")
    signs = page.grid(["Name", "Signature", "Date"], None, [7.4, 6.0, 4.0])
    signs.add_row().cells[0].text = "{{approver}}"
    return page.save(path, "{{project}} · {{doc_id}} · Version {{version}} · Prepared by Sentinel")


def template(folder: Path) -> Path:
    """The team's own template when there is one, else the default, written once."""
    path = folder / TEMPLATE
    return path if path.exists() else make_template(path)
