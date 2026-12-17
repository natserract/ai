"""Graph queries used by agentic navigation tools, the dashboard and the CLI."""
from __future__ import annotations

from pathlib import Path

from ..db import loads


def find_nodes(db, query: str, limit: int = 20, kinds: tuple[str, ...] | None = None) -> list[dict]:
    q = f"%{query}%"
    sql = "SELECT id, repo, kind, name, qualname, path, start_line, end_line, summary FROM nodes WHERE (name LIKE ? OR qualname LIKE ? OR id = ?)"
    params: list = [q, q, query]
    if kinds:
        sql += f" AND kind IN ({','.join('?' * len(kinds))})"
        params += list(kinds)
    sql += " ORDER BY CASE WHEN name = ? THEN 0 ELSE 1 END, length(qualname) LIMIT ?"
    params += [query, limit]
    return db.query(sql, params)


def resolve(db, ref: str) -> dict | None:
    n = db.one("SELECT * FROM nodes WHERE id = ?", (ref,))
    if n:
        return n
    hits = find_nodes(db, ref, limit=1, kinds=("function", "method", "class"))
    return hits[0] if hits else None


def who_calls(db, ref: str, limit: int = 30) -> list[dict]:
    n = resolve(db, ref)
    if not n:
        return []
    rows = db.query(
        "SELECT e.kind AS via, s.id, s.repo, s.qualname, s.path, s.start_line FROM edges e JOIN nodes s ON s.id = e.src "
        "WHERE e.dst = ? AND e.kind IN ('CALLS','INSTANTIATES','IMPORTS','CALLS_REMOTE','SUBSCRIBES','READS') LIMIT ?",
        (n["id"], limit))
    # consumers through resources this node produces
    for res in db.query("SELECT dst FROM edges WHERE src = ? AND kind IN ('EXPOSES','PUBLISHES','WRITES')", (n["id"],)):
        rows += db.query(
            "SELECT e.kind AS via, s.id, s.repo, s.qualname, s.path, s.start_line FROM edges e JOIN nodes s ON s.id = e.src "
            "WHERE e.dst = ? AND e.kind IN ('CALLS_REMOTE','SUBSCRIBES','READS') LIMIT ?", (res["dst"], limit))
    return rows[:limit]


def callees(db, ref: str, limit: int = 30) -> list[dict]:
    n = resolve(db, ref)
    if not n:
        return []
    return db.query(
        "SELECT e.kind AS via, d.id, d.repo, d.kind, d.qualname, d.path FROM edges e JOIN nodes d ON d.id = e.dst "
        "WHERE e.src = ? AND e.kind NOT IN ('CONTAINS') LIMIT ?", (n["id"], limit))


def find_contract(db, query: str, limit: int = 20) -> list[dict]:
    out = []
    for n in db.query("SELECT id, kind, name FROM nodes WHERE kind IN ('endpoint','topic','table') AND (name LIKE ? OR id LIKE ?) LIMIT ?",
                      (f"%{query}%", f"%{query}%", limit)):
        rels = db.query("SELECT e.kind, s.repo, s.qualname, s.path FROM edges e JOIN nodes s ON s.id = e.src WHERE e.dst = ?",
                        (n["id"],))
        out.append({"resource": n["id"], "kind": n["kind"], "relations": rels})
    return out


def read_symbol(ws, db, ref: str, max_lines: int = 200) -> dict:
    n = resolve(db, ref)
    if not n:
        return {"error": f"simbol '{ref}' tidak ditemukan"}
    text = ""
    root = None
    for r in ws.repos():
        if r.name == n["repo"]:
            root = r.path
    if root and n["path"]:
        p = Path(root) / n["path"]
        if p.exists():
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            s, e = (n["start_line"] or 1), (n["end_line"] or len(lines))
            text = "\n".join(f"{i}: {l}" for i, l in enumerate(lines[s - 1:min(e, s - 1 + max_lines)], s))
    meta = loads(n.get("meta"), {})
    return {"id": n["id"], "repo": n["repo"], "path": n["path"], "lines": [n["start_line"], n["end_line"]],
            "summary": n.get("summary"), "docstring": meta.get("docstring"), "code": text}


def system_stats(db) -> dict:
    return {
        "repos": db.query("SELECT name, last_sha, indexed_at FROM repos"),
        "counts": {r["kind"]: r["c"] for r in db.query("SELECT kind, COUNT(*) c FROM nodes GROUP BY kind")},
        "edges": {r["kind"]: r["c"] for r in db.query("SELECT kind, COUNT(*) c FROM edges GROUP BY kind")},
    }


def cross_repo_links(db, limit: int = 100) -> list[dict]:
    """Resource nodes that connect two or more repos (the contract map between services)."""
    rows = db.query(
        "SELECT e.dst AS resource, e.kind, s.repo FROM edges e JOIN nodes s ON s.id = e.src "
        "WHERE e.kind IN ('EXPOSES','CALLS_REMOTE','PUBLISHES','SUBSCRIBES','READS','WRITES','DEFINES') AND s.repo IS NOT NULL")
    by_res: dict[str, dict[str, set]] = {}
    for r in rows:
        by_res.setdefault(r["resource"], {}).setdefault(r["kind"], set()).add(r["repo"])
    out = []
    for res, kinds in by_res.items():
        repos = set().union(*kinds.values())
        if len(repos) > 1:
            out.append({"resource": res, "relations": {k: sorted(v) for k, v in kinds.items()}})
    return out[:limit]
