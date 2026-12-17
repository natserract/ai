"""OpenSpec-compatible specs and changes.

Layout (compatible with Fission-AI/OpenSpec):
  openspec/specs/<capability>/spec.md          current behaviour (source of truth)
  openspec/changes/<id>/proposal.md            why + what changes
  openspec/changes/<id>/design.md              technical decisions
  openspec/changes/<id>/tasks.md               checklist
  openspec/changes/<id>/specs/<cap>/spec.md    delta: ## ADDED / MODIFIED / REMOVED Requirements
  openspec/changes/archive/<date>-<id>/        archived (applied) changes

ReviewLoop rule: the agent only ever writes *changes*. Archiving (which rewrites the source of
truth) happens only through an approved action.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from ..util import slugify, today

REQ_RE = re.compile(r"^###\s+Requirement:\s*(.+?)\s*$")
SCN_RE = re.compile(r"^####\s+Scenario:\s*(.+?)\s*$")
DELTA_RE = re.compile(r"^##\s+(ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements\s*$", re.I)


@dataclass
class Scenario:
    name: str
    lines: list[str] = field(default_factory=list)

    @property
    def when(self) -> list[str]:
        return [re.sub(r"^\s*-\s*\*\*WHEN\*\*\s*", "", l) for l in self.lines if "**WHEN**" in l]

    @property
    def then(self) -> list[str]:
        return [re.sub(r"^\s*-\s*\*\*(THEN|AND)\*\*\s*", "", l) for l in self.lines if "**THEN**" in l or "**AND**" in l]


@dataclass
class Requirement:
    name: str
    text: str = ""
    scenarios: list[Scenario] = field(default_factory=list)

    @property
    def slug(self) -> str:
        return slugify(self.name)

    def render(self) -> str:
        out = [f"### Requirement: {self.name}", self.text.strip(), ""]
        for s in self.scenarios:
            out.append(f"#### Scenario: {s.name}")
            out.extend(s.lines)
            out.append("")
        return "\n".join(out).rstrip() + "\n"


@dataclass
class Spec:
    capability: str
    title: str = ""
    purpose: str = ""
    requirements: list[Requirement] = field(default_factory=list)
    path: Path | None = None

    def requirement(self, name_or_slug: str) -> Requirement | None:
        s = slugify(name_or_slug)
        return next((r for r in self.requirements if r.slug == s or r.name == name_or_slug), None)

    def render(self) -> str:
        out = [f"# {self.title or self.capability} Specification", "", "## Purpose", self.purpose.strip() or "TBD", "",
               "## Requirements", ""]
        for r in self.requirements:
            out.append(r.render())
        return "\n".join(out).rstrip() + "\n"


def _parse_requirements(lines: list[str]) -> list[Requirement]:
    reqs: list[Requirement] = []
    cur: Requirement | None = None
    scn: Scenario | None = None
    text_lines: list[str] = []
    for line in lines:
        m = REQ_RE.match(line)
        if m:
            if cur:
                cur.text = "\n".join(text_lines).strip()
            cur = Requirement(name=m.group(1))
            reqs.append(cur)
            scn, text_lines = None, []
            continue
        if cur is None:
            continue
        m = SCN_RE.match(line)
        if m:
            if scn is None:
                cur.text = "\n".join(text_lines).strip()
            scn = Scenario(name=m.group(1))
            cur.scenarios.append(scn)
            continue
        if scn is not None:
            if line.strip():
                scn.lines.append(line.rstrip())
        else:
            text_lines.append(line)
    if cur and not cur.scenarios:
        cur.text = "\n".join(text_lines).strip()
    return reqs


def parse_spec(capability: str, text: str) -> Spec:
    lines = text.splitlines()
    title = next((l[2:].replace("Specification", "").strip() for l in lines if l.startswith("# ")), capability)
    purpose_lines, in_purpose = [], False
    req_start = len(lines)
    for i, l in enumerate(lines):
        if l.strip().lower() == "## purpose":
            in_purpose = True
            continue
        if l.startswith("## "):
            in_purpose = False
            if l.strip().lower() == "## requirements":
                req_start = i + 1
            continue
        if in_purpose:
            purpose_lines.append(l)
    return Spec(capability=capability, title=title, purpose="\n".join(purpose_lines).strip(),
                requirements=_parse_requirements(lines[req_start:]))


def specs_dir(ws) -> Path:
    return ws.openspec_dir / "specs"


def changes_dir(ws) -> Path:
    return ws.openspec_dir / "changes"


def list_specs(ws) -> list[Spec]:
    out = []
    d = specs_dir(ws)
    if d.exists():
        for p in sorted(d.glob("*/spec.md")):
            s = parse_spec(p.parent.name, p.read_text(encoding="utf-8"))
            s.path = p
            out.append(s)
    return out


def read_spec(ws, capability: str) -> Spec | None:
    p = specs_dir(ws) / capability / "spec.md"
    if not p.exists():
        return None
    s = parse_spec(capability, p.read_text(encoding="utf-8"))
    s.path = p
    return s


def write_spec(ws, spec: Spec) -> Path:
    p = specs_dir(ws) / spec.capability / "spec.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(spec.render(), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# changes / deltas
# ---------------------------------------------------------------------------

@dataclass
class Delta:
    capability: str
    added: list[Requirement] = field(default_factory=list)
    modified: list[Requirement] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    def render(self) -> str:
        out = []
        if self.added:
            out.append("## ADDED Requirements\n")
            out += [r.render() for r in self.added]
        if self.modified:
            out.append("## MODIFIED Requirements\n")
            out += [r.render() for r in self.modified]
        if self.removed:
            out.append("## REMOVED Requirements\n")
            out += [f"### Requirement: {n}\n" for n in self.removed]
        return "\n".join(out).strip() + "\n" if out else ""

    @property
    def empty(self) -> bool:
        return not (self.added or self.modified or self.removed)


@dataclass
class Change:
    id: str
    path: Path
    proposal: str = ""
    design: str = ""
    tasks: str = ""
    deltas: list[Delta] = field(default_factory=list)
    archived: bool = False


def parse_delta(capability: str, text: str) -> Delta:
    d = Delta(capability=capability)
    section = None
    buf: dict[str, list[str]] = {"ADDED": [], "MODIFIED": [], "REMOVED": [], "RENAMED": []}
    for line in text.splitlines():
        m = DELTA_RE.match(line)
        if m:
            section = m.group(1).upper()
            continue
        if section:
            buf[section].append(line)
    d.added = _parse_requirements(buf["ADDED"])
    d.modified = _parse_requirements(buf["MODIFIED"])
    d.removed = [r.name for r in _parse_requirements(buf["REMOVED"])]
    return d


def read_change(ws, change_id: str) -> Change | None:
    p = changes_dir(ws) / change_id
    archived = False
    if not p.exists():
        hits = sorted((changes_dir(ws) / "archive").glob(f"*-{change_id}")) if (changes_dir(ws) / "archive").exists() else []
        if not hits:
            return None
        p, archived = hits[-1], True
    ch = Change(id=change_id, path=p, archived=archived)
    for name in ("proposal", "design", "tasks"):
        f = p / f"{name}.md"
        if f.exists():
            setattr(ch, name, f.read_text(encoding="utf-8"))
    for sp in sorted((p / "specs").glob("*/spec.md")) if (p / "specs").exists() else []:
        ch.deltas.append(parse_delta(sp.parent.name, sp.read_text(encoding="utf-8")))
    return ch


def list_changes(ws, include_archived: bool = False) -> list[Change]:
    out = []
    d = changes_dir(ws)
    if not d.exists():
        return out
    for p in sorted(d.iterdir()):
        if p.is_dir() and p.name != "archive":
            c = read_change(ws, p.name)
            if c:
                out.append(c)
    if include_archived and (d / "archive").exists():
        for p in sorted((d / "archive").iterdir()):
            cid = p.name[11:] if re.match(r"\d{4}-\d{2}-\d{2}-", p.name) else p.name
            c = read_change(ws, cid)
            if c:
                out.append(c)
    return out


def write_change(ws, change_id: str, *, proposal: str, design: str = "", tasks: str = "",
                 deltas: list[Delta] | None = None) -> Change:
    p = changes_dir(ws) / change_id
    p.mkdir(parents=True, exist_ok=True)
    (p / "proposal.md").write_text(proposal.strip() + "\n", encoding="utf-8")
    if design:
        (p / "design.md").write_text(design.strip() + "\n", encoding="utf-8")
    if tasks:
        (p / "tasks.md").write_text(tasks.strip() + "\n", encoding="utf-8")
    for d in deltas or []:
        if d.empty:
            continue
        sp = p / "specs" / d.capability / "spec.md"
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(d.render(), encoding="utf-8")
    return read_change(ws, change_id)  # type: ignore[return-value]


def archive_change(ws, change_id: str) -> list[tuple[str, str]]:
    """Apply a change's deltas to the specs and move it to changes/archive/. Returns touched (cap, req slug)."""
    ch = read_change(ws, change_id)
    if not ch or ch.archived:
        raise ValueError(f"Change '{change_id}' tidak ada atau sudah diarsipkan")
    touched = []
    for d in ch.deltas:
        spec = read_spec(ws, d.capability) or Spec(capability=d.capability, title=d.capability)
        for name in d.removed:
            spec.requirements = [r for r in spec.requirements if r.slug != slugify(name)]
            touched.append((d.capability, slugify(name)))
        for r in d.modified:
            idx = next((i for i, x in enumerate(spec.requirements) if x.slug == r.slug), None)
            if idx is None:
                spec.requirements.append(r)
            else:
                spec.requirements[idx] = r
            touched.append((d.capability, r.slug))
        for r in d.added:
            if spec.requirement(r.name) is None:
                spec.requirements.append(r)
            touched.append((d.capability, r.slug))
        write_spec(ws, spec)
    dest = changes_dir(ws) / "archive" / f"{today()}-{change_id}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(ch.path), str(dest))
    return touched


def changes_in_paths(paths: list[str]) -> list[str]:
    ids = []
    for p in paths:
        m = re.match(r"^openspec/changes/(?!archive/)([^/]+)/", p)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def deltas_from_json(items: list[dict]) -> list[Delta]:
    """Build deltas from the LLM 'spec_change' JSON shape."""
    out = []
    for d in items or []:
        delta = Delta(capability=slugify(d.get("capability") or "general"))
        for key, target in (("added", delta.added), ("modified", delta.modified)):
            for r in d.get(key) or []:
                req = Requirement(name=r.get("name", "Unnamed"), text=r.get("text", ""))
                for s in r.get("scenarios") or []:
                    lines = [f"- **WHEN** {w}" for w in _as_list(s.get("when"))]
                    lines += [f"- **THEN** {t}" for t in _as_list(s.get("then"))]
                    req.scenarios.append(Scenario(name=s.get("name", "default"), lines=lines))
                target.append(req)
        delta.removed = [r if isinstance(r, str) else r.get("name", "") for r in d.get("removed") or []]
        out.append(delta)
    return out


def _as_list(v) -> list[str]:
    if v is None:
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]
