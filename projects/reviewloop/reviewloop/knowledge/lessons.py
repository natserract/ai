"""Lessons: evidence-backed harness edits (.reviewloop/lessons/<date>-<slug>.md)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..util import read_front_matter, write_front_matter, slugify, today


@dataclass
class Lesson:
    id: str
    title: str
    status: str = "proposed"   # proposed | adopted | rejected
    edits: list[dict] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    metrics_before: dict = field(default_factory=dict)
    metrics_after: dict = field(default_factory=dict)
    approver: str = ""
    created: str = ""
    body: str = ""
    path: Path | None = None


def lessons_dir(ws) -> Path:
    return ws.path("lessons")


def load_lessons(ws) -> list[Lesson]:
    d = lessons_dir(ws)
    out = []
    if not d.exists():
        return out
    for p in sorted(d.glob("*.md")):
        meta, body = read_front_matter(p.read_text(encoding="utf-8"))
        out.append(Lesson(id=p.stem, title=meta.get("title", p.stem), status=meta.get("status", "proposed"),
                          edits=list(meta.get("edits") or []), evidence=list(meta.get("evidence") or []),
                          metrics_before=meta.get("metrics_before") or {}, metrics_after=meta.get("metrics_after") or {},
                          approver=meta.get("approver", ""), created=str(meta.get("created", "")), body=body, path=p))
    return out


def save_lesson(ws, lesson: Lesson) -> Path:
    if not lesson.id:
        lesson.id = f"{today()}-{slugify(lesson.title, 40)}"
    p = lessons_dir(ws) / f"{lesson.id}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    meta = {"title": lesson.title, "status": lesson.status, "edits": lesson.edits, "evidence": lesson.evidence,
            "metrics_before": lesson.metrics_before, "metrics_after": lesson.metrics_after,
            "approver": lesson.approver, "created": lesson.created or today()}
    p.write_text(write_front_matter(meta, lesson.body or ""), encoding="utf-8")
    lesson.path = p
    return p


def get_lesson(ws, lesson_id: str) -> Lesson | None:
    return next((l for l in load_lessons(ws) if l.id == lesson_id), None)
