from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..util import sha

SEVERITIES = ["blocker", "major", "minor", "nit", "info"]
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}


@dataclass
class Finding:
    skill: str
    severity: str
    category: str
    title: str
    body: str = ""
    path: str | None = None
    line: int | None = None
    evidence: str = ""
    why: str = ""
    suggestion: str = ""
    confidence: float = 0.7
    cwe: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    id: int | None = None
    status: str = "draft"            # draft | suppressed | approved | published | accepted | dismissed | dropped
    visibility: str = "publish"      # publish | dashboard_only

    @property
    def fingerprint(self) -> str:
        norm = re.sub(r"[^a-z0-9]+", " ", self.title.lower()).strip()
        return sha(f"{self.skill}|{self.category}|{self.path}|{norm}")

    def normalize(self) -> "Finding":
        self.severity = self.severity.lower() if self.severity and self.severity.lower() in SEV_RANK else "minor"
        try:
            self.confidence = max(0.0, min(1.0, float(self.confidence)))
        except (TypeError, ValueError):
            self.confidence = 0.5
        if self.line is not None:
            try:
                self.line = int(self.line)
            except (TypeError, ValueError):
                self.line = None
        return self


@dataclass
class Question:
    text: str
    options: list[str] = field(default_factory=list)
    capability: str | None = None
    recipient: str | None = None
    role: str | None = None
    reason: str = ""
    confidence: float = 0.5
    channel: str = "github"          # github | slack
    strict_approval: bool = False
    id: int | None = None

    @property
    def fingerprint(self) -> str:
        return sha(re.sub(r"\W+", " ", self.text.lower()).strip())


@dataclass
class ScanTarget:
    kind: str                        # github | local | patch
    repo: str | None = None
    pr: int | None = None
    base: str | None = None
    head: str | None = None
    patch_path: str | None = None
    title: str | None = None
    body: str | None = None
    author: str | None = None

    @property
    def key(self) -> str:
        if self.kind == "github":
            return f"{self.repo}#{self.pr}"
        if self.kind == "local":
            return f"{self.repo}:{self.base}...{self.head}"
        return f"{self.repo}:patch:{Path(self.patch_path or '').name}"


@dataclass
class ScanContext:
    ws: Any
    db: Any
    llm: Any
    target: ScanTarget
    scan_id: int = 0
    repo_name: str = ""
    repo_github: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    diff_text: str = ""
    diffs: list = field(default_factory=list)
    base_texts: dict[str, str] = field(default_factory=dict)
    head_root: Path | None = None
    impact: Any = None
    sources: list = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    specs: list = field(default_factory=list)
    pr_changes: list = field(default_factory=list)
    terms: list = field(default_factory=list)
    bundle: Any = None
    skills_run: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    report_terms: list = field(default_factory=list)
    security: dict[str, Any] = field(default_factory=dict)
    spec_change_id: str | None = None
    glossary_drafts: list[str] = field(default_factory=list)
    tldr: str = ""
    risk: str = "low"
    warnings: list[str] = field(default_factory=list)
    lang: str = "id"
    reviewer: str | None = None
    harness: dict = field(default_factory=dict)
