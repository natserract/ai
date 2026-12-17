"""Blast-radius analysis: diff → changed symbols → reverse dependencies (N hops, cross-repo)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..db import loads
from ..gitutil.diff import FileDiff
from .parser import parse_source, language_for

DEPENDENT_EDGES = ("CALLS", "INSTANTIATES", "IMPORTS")
PRODUCER_EDGES = ("EXPOSES", "PUBLISHES", "WRITES", "DEFINES")
CONSUMER_EDGES = ("CALLS_REMOTE", "SUBSCRIBES", "READS")


@dataclass
class Affected:
    id: str
    kind: str
    name: str
    repo: str | None
    path: str | None
    line: int | None
    hops: int
    via: str
    from_id: str
    cross_repo: bool = False
    score: float = 0.0


@dataclass
class Impact:
    repo: str
    changed: list[dict] = field(default_factory=list)
    removed_symbols: list[dict] = field(default_factory=list)
    affected: list[Affected] = field(default_factory=list)
    resources: dict[str, list[str]] = field(default_factory=lambda: {"endpoint": [], "topic": [], "table": [], "flag": []})
    capabilities: list[dict] = field(default_factory=list)
    owners: list[str] = field(default_factory=list)
    repos: list[str] = field(default_factory=list)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)

    @property
    def affected_count(self) -> int:
        return len(self.affected)

    def cross_repo_consumers(self) -> list[Affected]:
        return [a for a in self.affected if a.cross_repo]

    def summary_dict(self) -> dict:
        return {
            "changed": [c["qualname"] or c["name"] for c in self.changed],
            "removed": [r["qualname"] for r in self.removed_symbols],
            "affected": [{"name": a.name, "repo": a.repo, "path": a.path, "hops": a.hops, "via": a.via}
                         for a in self.affected[:50]],
            "resources": self.resources, "capabilities": [c["name"] for c in self.capabilities],
            "owners": self.owners, "repos": self.repos,
        }


def _innermost(nodes: list[dict], line: int) -> dict | None:
    best = None
    for n in nodes:
        if n["start_line"] and n["end_line"] and n["start_line"] <= line <= n["end_line"]:
            if best is None or (n["end_line"] - n["start_line"]) < (best["end_line"] - best["start_line"]):
                best = n
    return best


def changed_nodes(db, repo: str, diffs: list[FileDiff]) -> list[dict]:
    out: dict[str, dict] = {}
    for fd in diffs:
        if fd.status == "deleted":
            continue
        nodes = db.query("SELECT * FROM nodes WHERE repo = ? AND path = ? AND kind IN ('function','method','class')",
                         (repo, fd.path))
        module_level = False
        for line in sorted(fd.touched_new_lines):
            n = _innermost(nodes, line)
            if n:
                out[n["id"]] = n
            else:
                module_level = True
        if module_level or not nodes or fd.status == "added":
            f = db.one("SELECT * FROM nodes WHERE id = ?", (f"file:{repo}:{fd.path}",))
            if f:
                out[f["id"]] = f
    return list(out.values())


def removed_symbols(diffs: list[FileDiff], base_texts: dict[str, str], db, repo: str) -> list[dict]:
    """Symbols that existed in the base version and are gone in head (possible broken callers)."""
    out = []
    for fd in diffs:
        old_path = fd.old_path or fd.path
        text = base_texts.get(old_path)
        if not text or not language_for(old_path):
            continue
        try:
            pf = parse_source(old_path, text)
        except Exception:
            continue
        head_quals = {r["qualname"] for r in db.query("SELECT qualname FROM nodes WHERE repo = ? AND path = ?",
                                                      (repo, fd.path))}
        for s in pf.symbols:
            if s.qualname in head_quals:
                continue
            if fd.status == "deleted" or any(s.start <= ln <= s.end for ln in fd.removed):
                out.append({"name": s.name, "qualname": s.qualname, "path": old_path, "kind": s.kind,
                            "start_line": s.start})
    return out


def compute_impact(db, repo: str, diffs: list[FileDiff], *, max_hops: int = 3,
                   base_texts: dict[str, str] | None = None, limit: int = 250) -> Impact:
    imp = Impact(repo=repo, changed_files=[d.path for d in diffs])
    imp.changed = changed_nodes(db, repo, diffs)
    imp.removed_symbols = removed_symbols(diffs, base_texts or {}, db, repo)
    node_cache: dict[str, dict | None] = {}

    def node(nid: str) -> dict | None:
        if nid not in node_cache:
            node_cache[nid] = db.one("SELECT * FROM nodes WHERE id = ?", (nid,))
        return node_cache[nid]

    visited: dict[str, Affected] = {}
    changed_ids = {c["id"] for c in imp.changed}

    def add(nid: str, hops: int, via: str, from_id: str):
        if nid in changed_ids or nid in visited:
            return False
        n = node(nid)
        if not n:
            return False
        if n["kind"] in ("endpoint", "topic", "table", "flag"):
            lst = imp.resources.setdefault(n["kind"], [])
            if n["name"] not in lst:
                lst.append(n["name"])
            return False
        cross = bool(n["repo"]) and n["repo"] != repo
        score = (3 - min(hops, 3)) + (2 if cross else 0) + (1 if via in CONSUMER_EDGES else 0)
        visited[nid] = Affected(id=nid, kind=n["kind"], name=n["qualname"] or n["name"], repo=n["repo"], path=n["path"],
                                line=n["start_line"], hops=hops, via=via, from_id=from_id, cross_repo=cross, score=score)
        imp.edges.append((from_id, nid, via))
        return True

    frontier = list(changed_ids)
    # removed symbols: anything still calling them by name is affected at hop 1
    for rs in imp.removed_symbols:
        for r in db.query("SELECT src, path, line, repo FROM refs WHERE name = ? AND kind = 'call'", (rs["name"],)):
            if r["src"].startswith(f"sym:{repo}:{rs['path']}:") or r["src"] == f"file:{repo}:{rs['path']}":
                continue
            pseudo = f"removed:{rs['qualname']}"
            if add(r["src"], 1, "CALLS_REMOVED", pseudo):
                frontier.append(r["src"])

    for hop in range(1, max_hops + 1):
        nxt = []
        for nid in frontier:
            # direct dependents
            for e in db.query(f"SELECT src, kind FROM edges WHERE dst = ? AND kind IN ({','.join('?' * len(DEPENDENT_EDGES))})",
                              (nid, *DEPENDENT_EDGES)):
                if add(e["src"], hop, e["kind"], nid):
                    nxt.append(e["src"])
            # if a method/class changed, file-level importers of its file are weak dependents (hop+1 only for files)
            # resource propagation: producer → resource → consumers
            for e in db.query(f"SELECT dst, kind FROM edges WHERE src = ? AND kind IN ({','.join('?' * len(PRODUCER_EDGES))})",
                              (nid, *PRODUCER_EDGES)):
                res = e["dst"]
                add(res, hop, e["kind"], nid)
                imp.edges.append((nid, res, e["kind"]))
                for c in db.query(f"SELECT src, kind FROM edges WHERE dst = ? AND kind IN ({','.join('?' * len(CONSUMER_EDGES))})",
                                  (res, *CONSUMER_EDGES)):
                    if add(c["src"], hop, c["kind"], res):
                        nxt.append(c["src"])
            # changed code that *consumes* a resource: note the resource (useful context, not a dependent)
            for e in db.query(f"SELECT dst FROM edges WHERE src = ? AND kind IN ({','.join('?' * len(CONSUMER_EDGES))}, 'GUARDED_BY')",
                              (nid, *CONSUMER_EDGES)):
                add(e["dst"], hop, "USES", nid)
            if len(visited) >= limit:
                break
        frontier = nxt
        if not frontier or len(visited) >= limit:
            break

    imp.affected = sorted(visited.values(), key=lambda a: (-a.score, a.hops, a.name))
    # capabilities + owners + repos
    files = {(c["repo"], c["path"]) for c in imp.changed if c.get("path")}
    files |= {(a.repo, a.path) for a in imp.affected if a.path and a.hops <= 2}
    caps: dict[str, dict] = {}
    owners: set[str] = set()
    for (r, p) in files:
        fid = f"file:{r}:{p}"
        for e in db.query("SELECT dst, kind FROM edges WHERE src = ? AND kind IN ('SUPPORTS','OWNED_BY')", (fid,)):
            n = node(e["dst"])
            if not n:
                continue
            if e["kind"] == "SUPPORTS":
                caps[n["id"]] = {"id": n["id"].split(":", 1)[1], "name": n["name"],
                                 "critical": bool(loads(n["meta"], {}).get("critical"))}
            else:
                owners.add(n["name"])
    for kind in ("endpoint",):
        for name in imp.resources.get(kind, []):
            for e in db.query("SELECT dst FROM edges WHERE src = ? AND kind = 'SUPPORTS'", (f"endpoint:{name}",)):
                n = node(e["dst"])
                if n:
                    caps[n["id"]] = {"id": n["id"].split(":", 1)[1], "name": n["name"],
                                     "critical": bool(loads(n["meta"], {}).get("critical"))}
    imp.capabilities = sorted(caps.values(), key=lambda c: (not c["critical"], c["name"]))
    imp.owners = sorted(owners)
    imp.repos = sorted({repo} | {a.repo for a in imp.affected if a.repo})
    return imp


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------

def _mid(nid: str) -> str:
    import hashlib

    return "n" + hashlib.md5(nid.encode()).hexdigest()[:8]


def _label(text: str) -> str:
    return text.replace('"', "'").replace("[", "(").replace("]", ")").replace("<", "‹").replace(">", "›")[:60]


def to_mermaid(imp: Impact, max_nodes: int = 25) -> str:
    keep = {c["id"]: c for c in imp.changed[:10]}
    aff = imp.affected[:max_nodes]
    lines = ["flowchart LR"]
    groups: dict[str, list[str]] = {}
    for c in keep.values():
        groups.setdefault(c["repo"] or "shared", []).append(
            f'{_mid(c["id"])}["{_label(c["qualname"] or c["name"])}"]:::changed')
    for a in aff:
        groups.setdefault(a.repo or "shared", []).append(f'{_mid(a.id)}["{_label(a.name)}"]')
    res_nodes = set()
    for (src, dst, kind) in imp.edges:
        if dst.split(":", 1)[0] in ("endpoint", "topic", "table", "grpc", "graphql"):
            res_nodes.add(dst)
    for r in sorted(res_nodes)[:12]:
        groups.setdefault("shared", []).append(f'{_mid(r)}(["{_label(r.split(":", 1)[1])}"]):::resource')
    for repo, items in groups.items():
        lines.append(f'  subgraph {_mid("repo" + repo)}["{_label(repo)}"]')
        lines += [f"    {i}" for i in items]
        lines.append("  end")
    ids = set(keep) | {a.id for a in aff} | res_nodes
    seen = set()
    for (src, dst, kind) in imp.edges:
        if src in ids and dst in ids and (src, dst) not in seen:
            seen.add((src, dst))
            # arrow points from the dependent to what it depends on, labelled with the relation
            if kind in ("EXPOSES", "PUBLISHES", "WRITES", "DEFINES", "USES"):
                lines.append(f"  {_mid(src)} -->|{kind.lower()}| {_mid(dst)}")
            else:
                lines.append(f"  {_mid(dst)} -->|{kind.lower()}| {_mid(src)}")
    lines.append("  classDef changed fill:#fde68a,stroke:#b45309,stroke-width:2px")
    lines.append("  classDef resource fill:#e0f2fe,stroke:#0369a1")
    return "\n".join(lines)


def to_cytoscape(imp: Impact, max_nodes: int = 80) -> list[dict]:
    els: list[dict] = []
    ids = set()
    for c in imp.changed:
        ids.add(c["id"])
        els.append({"data": {"id": c["id"], "label": c["qualname"] or c["name"], "repo": c["repo"],
                             "path": c["path"], "type": "changed"}})
    for a in imp.affected[:max_nodes]:
        ids.add(a.id)
        els.append({"data": {"id": a.id, "label": a.name, "repo": a.repo, "path": a.path,
                             "type": "cross" if a.cross_repo else "affected", "hops": a.hops}})
    for (src, dst, kind) in imp.edges:
        if dst not in ids and dst.split(":", 1)[0] in ("endpoint", "topic", "table", "flag", "grpc", "graphql"):
            ids.add(dst)
            els.append({"data": {"id": dst, "label": dst.split(":", 1)[1], "type": "resource"}})
    for i, (src, dst, kind) in enumerate(imp.edges):
        if src in ids and dst in ids:
            els.append({"data": {"id": f"e{i}", "source": src, "target": dst, "label": kind}})
    return els


def impact_to_json(imp: Impact) -> str:
    return json.dumps(imp.summary_dict(), ensure_ascii=False)
