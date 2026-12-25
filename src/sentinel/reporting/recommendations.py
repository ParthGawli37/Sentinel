"""The recommendations document: what to add or improve, why, where and how (ADR-053)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.history.discussion import DocumentVersion
from sentinel.history.ideas import Idea, IdeaKind
from sentinel.reporting.qa_docs import TO_CONFIRM, QaDocData
from sentinel.reporting.word_page import WordPage

RECOMMENDATIONS = "recommendations"
TEMPLATE = "recommendations.docx"
KINDS = {IdeaKind.NEW: "New feature", IdeaKind.IMPROVE: "Improvement"}
SOURCES = {"app": "The app", "web": "The web", "talk": "Discussion", "bug": "Bug list"}


class Basis(BaseModel):
    """How much of the app the ideas are based on."""

    modules: list[str]
    pages: int
    unexplored: list[str] = []


def build_recommendations(
    project: str, ideas: list[Idea], basis: Basis, versions: list[DocumentVersion]
) -> QaDocData:
    now = versions[-1]

    def day(stamp: str) -> str:
        return f"{datetime.fromisoformat(stamp).astimezone():%Y-%m-%d}"

    links = list(dict.fromkeys(link for i in ideas for p in i.proof for link in p.links))
    fields = {
        "project": project,
        "doc_id": f"REC-{project.upper()}",
        "version": f"{now.version}.0",
        "date": day(now.created_at),
        "author": "Sentinel (QA agent)",
        "n_ideas": str(len(ideas)),
        "modules": ", ".join(basis.modules) or "none",
        "pages": str(basis.pages),
        "unexplored": ", ".join(basis.unexplored) or "none that Sentinel knows of",
    }
    rows = [
        {
            "id": i.code,
            "kind": KINDS[i.kind],
            "title": i.title,
            "why": i.why,
            "where": i.module,
            "roles": ", ".join(i.roles) or TO_CONFIRM,
            "how": "\n".join(f"{n}. {s}" for n, s in enumerate(i.how, 1)) or TO_CONFIRM,
            "checks": "\n".join(f"- {c}" for c in i.checks) or TO_CONFIRM,
            "priority": i.priority.value.title(),
            "priority_full": i.priority.value.title()
            + (f": {i.priority_why}" if i.priority_why else ""),
            "proof": "\n".join(
                f"- {SOURCES[p.source]}: {_short(p.text)}"
                + (f" ({', '.join(p.links)})" if p.links else "")
                for p in i.proof
            ),
            "effort": "To be estimated by the developers",
        }
        for i in ideas
    ]
    return QaDocData(
        fields=fields,
        tables={
            "rec": rows,
            "rev": [
                {"version": f"{v.version}.0", "date": day(v.created_at), "change": v.change}
                for v in versions
            ],
            "ref": [{"text": link} for link in links]
            or [{"text": "No web pages were used for this version."}],
        },
    )


def _short(text: str, limit: int = 400) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def make_template(path: Path) -> Path:
    page = WordPage(landscape=False)
    page.title(
        "Feature Recommendations",
        "{{project}}",
        "Document {{doc_id}} · Version {{version}} · {{date}}",
    )
    page.heading("Document control")
    page.key_values(
        [
            ("Document ID", "{{doc_id}}"),
            ("Version", "{{version}}"),
            ("Date", "{{date}}"),
            ("Application", "{{project}}"),
            ("Prepared by", "{{author}}"),
            ("Status", "Draft for review"),
        ],
        (5.0, 12.4),
    )
    page.heading("Revision history", 2)
    page.grid(
        ["Version", "Date", "What changed"],
        ["{{rev.version}}", "{{rev.date}}", "{{rev.change}}"],
        [2.4, 3.0, 12.0],
    )
    page.heading("1. About this document")
    page.text(
        "These are recommendations: ideas to make the product more useful. They are not bugs. "
        "Bugs are reported separately."
    )
    page.heading("What they are based on", 2)
    page.bullets(
        "Modules explored: {{modules}}.",
        "Pages seen: {{pages}}. Not explored yet: {{unexplored}}.",
        '"Not seen" means Sentinel did not come across it in what it explored. Please check that '
        "it is really missing before planning the work.",
    )
    page.heading("2. Overview ({{n_ideas}})")
    page.grid(
        ["No.", "Recommendation", "Type", "Where", "Priority", "Decision"],
        ["{{rec.id}}", "{{rec.title}}", "{{rec.kind}}", "{{rec.where}}", "{{rec.priority}}", ""],
        [1.9, 5.8, 2.7, 2.9, 1.8, 2.3],
    )
    page.heading("3. The recommendations")
    page.key_values(  # every row belongs to one recommendation: the whole table repeats
        [
            ("{{rec.id}}  {{rec.kind}}", "{{rec.title}}"),
            ("Why", "{{rec.why}}"),
            ("Where", "{{rec.where}}"),
            ("For which roles", "{{rec.roles}}"),
            ("How it would work", "{{rec.how}}"),
            ("How to test it", "{{rec.checks}}"),
            ("Priority for users", "{{rec.priority_full}}"),
            ("Effort", "{{rec.effort}}"),
            ("Evidence", "{{rec.proof}}"),
        ],
        (3.9, 13.5),
    )
    page.heading("4. Web pages used")
    page.bullets("{{ref.text}}")
    return page.save(path, "{{project}} · {{doc_id}} · Version {{version}} · Prepared by Sentinel")


def template(folder: Path) -> Path:
    path = folder / TEMPLATE
    return path if path.exists() else make_template(path)
