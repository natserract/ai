"""Skill = folder with SKILL.md (front-matter + instructions).

Front-matter keys
  name, description
  kind: findings | spec | glossary | security     (default findings)
  agentic: bool                                   (use graph navigation tools when the provider supports them)
  triggers:
    always: bool
    paths: [globs]          languages: [python, go, ...]      labels: [PR labels]
    content: [regexes on added lines]              cross_repo: bool       critical_capability: bool
    manifests: bool
  severity_floor: nit|minor|...                    (drop findings below)
Built-ins live in reviewloop/skills/builtin/; team skills in .reviewloop/skills/<name>/SKILL.md
override built-ins with the same name.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..util import read_front_matter

BUILTIN_DIR = Path(__file__).parent / "builtin"


@dataclass
class Skill:
    name: str
    description: str = ""
    kind: str = "findings"
    agentic: bool = False
    triggers: dict = field(default_factory=dict)
    severity_floor: str | None = None
    instructions: str = ""
    path: Path | None = None
    builtin: bool = True


def _load_dir(d: Path, builtin: bool) -> dict[str, Skill]:
    out = {}
    if not d.exists():
        return out
    for p in sorted(d.glob("*/SKILL.md")):
        meta, body = read_front_matter(p.read_text(encoding="utf-8"))
        name = meta.get("name") or p.parent.name
        out[name] = Skill(name=name, description=meta.get("description", ""), kind=meta.get("kind", "findings"),
                          agentic=bool(meta.get("agentic", False)), triggers=meta.get("triggers") or {},
                          severity_floor=meta.get("severity_floor"), instructions=body.strip(), path=p, builtin=builtin)
    return out


def load_skills(ws, harness: dict | None = None) -> list[Skill]:
    skills = _load_dir(BUILTIN_DIR, True)
    skills.update(_load_dir(ws.path("skills"), False))
    disabled = {k for k, v in ((harness or {}).get("skills") or {}).items() if (v or {}).get("disabled")}
    return [s for n, s in sorted(skills.items()) if n not in disabled]
