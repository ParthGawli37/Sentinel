"""ResearchService: look something up on the public web, without being asked (ADR-042).

Read-only, so it needs no yes. It still goes through the tool pipeline (rule 4): policy,
evidence and audit. What is private (logins, email addresses, phone numbers, keys and the
address of the app under test) is taken out of the question before it leaves this PC.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from sentinel.core.ids import new_id
from sentinel.core.redact import MASK, Redactor
from sentinel.evidence.store import EvidenceStore
from sentinel.policy.audit import AuditLog
from sentinel.policy.engine import EnvClass, PolicyEngine
from sentinel.ports.headless import HeadlessApprovalPort
from sentinel.runtime.cancellation import CancellationToken
from sentinel.tools.contract import ToolContext
from sentinel.tools.pipeline import ToolPipeline
from sentinel.tools.registry import ToolRegistry
from sentinel.tools.research import WEB_SEARCH, web_search_tool
from sentinel.workspace.profiles import Project, ProjectStore

_CITE = re.compile(r"【[^】]*】")
_URL = re.compile(r"https?://[^\s<>\"'|)\]】]+")
_SOURCE_LINE = re.compile(r"^\W*SOURCES?\b.*$", re.IGNORECASE | re.MULTILINE)
_PERSONAL = re.compile(r"\S+@\S+\.\w+|\+?\d[\d -]{7,}\d")


@dataclass
class Found:
    text: str = ""
    sources: list[str] = field(default_factory=list[str])
    problem: str = ""  # why the search did not work, in plain words


class ResearchService:
    def __init__(
        self,
        home: Path,
        *,
        search: Callable[[str], str],
        private: Callable[[str], Iterable[str]] | None = None,
    ) -> None:
        """``private`` gives a project's saved user names and passwords, and any keys."""
        self._projects = ProjectStore(home)
        self._search = search
        self._private = private

    def question(self, project_name: str, text: str) -> str:
        """The question as it may leave this PC."""
        hosts = [urlsplit(t.url).hostname or "" for t in self._projects.get(project_name).targets]
        for host in filter(None, hosts):
            text = re.sub(rf"(?:\w+://)?{re.escape(host)}\S*", " ", text, flags=re.IGNORECASE)
        hidden = list(self._private(project_name)) if self._private else list[str]()
        for value in sorted({v for v in hidden if len(v) >= 4}, key=len, reverse=True):
            text = text.replace(value, " ")
        text = Redactor()(_PERSONAL.sub(" ", text)).replace(MASK, " ")
        return " ".join(text.split())[:600]

    def look_up(self, project_name: str, question: str, cancel: CancellationToken) -> Found:
        """``question`` as cleaned by ``question()``."""
        project = self._projects.open(project_name)
        try:
            seen = self._pipeline(project).invoke(
                WEB_SEARCH, {"question": question}, ToolContext(new_id("ask"), cancel)
            )
        finally:
            project.close()
        text = seen.text.rsplit("\nEvidence: ", 1)[0]
        if not seen.ok:
            return Found(problem=text.split(": ", 1)[-1][:200])
        sources = list(dict.fromkeys(u.rstrip(".,;") for u in _URL.findall(text)))[:4]
        return Found(text=_CITE.sub("", _SOURCE_LINE.sub("", text)).strip(), sources=sources)

    def _pipeline(self, project: Project) -> ToolPipeline:
        return ToolPipeline(
            registry=ToolRegistry([web_search_tool(self._search)]),
            policy=PolicyEngine(),
            approvals=HeadlessApprovalPort(),
            evidence=EvidenceStore(project.evidence_dir, project.db),
            audit=AuditLog(project.db),
            # The public web is treated like a live site: looking is allowed, nothing else.
            classify=lambda _target: EnvClass.PRODUCTION,
        )
