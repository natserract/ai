"""Incremental code-graph indexer (per repo, linked across repos through shared resource nodes).

Node ids
  file:<repo>:<path>            sym:<repo>:<path>:<qualname>
  endpoint:<METHOD> <path>      grpc:<Service>/<Method>       graphql:<Type>.<field>
  topic:<name>   table:<name>   flag:<name>   package:<eco>:<name>   owner:<handle>   capability:<id>

Resource nodes (endpoint/topic/table/...) have no repo, so a route exposed in repo A and an
HTTP client call in repo B meet at the same node — that is the cross-repo link.
"""
from __future__ import annotations

import json
import os
import posixpath
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..util import sha, now_iso, glob_match
from .contracts import is_contract, parse_contract, parse_codeowners, codeowners_match
from .manifests import is_manifest, parse_manifest
from .parser import language_for, parse_source

SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", ".tox", ".mypy_cache",
             ".pytest_cache", ".next", "target", ".idea", ".vscode", "coverage", ".reviewloop", ".gradle", "out"}
MAX_FILE_BYTES = 1_000_000

RESOURCE_EDGE = {"route": "EXPOSES", "http_client": "CALLS_REMOTE", "publish": "PUBLISHES", "subscribe": "SUBSCRIBES",
                 "sql_read": "READS", "sql_write": "WRITES", "flag": "GUARDED_BY"}
RESOURCE_PREFIX = {"route": "endpoint", "http_client": "endpoint", "publish": "topic", "subscribe": "topic",
                   "sql_read": "table", "sql_write": "table", "flag": "flag"}


@dataclass
class IndexStats:
    repo: str
    scanned: int = 0
    changed: int = 0
    removed: int = 0
    symbols: int = 0
    edges: int = 0
    errors: list[str] = field(default_factory=list)


def file_id(repo: str, path: str) -> str:
    return f"file:{repo}:{path}"


def sym_id(repo: str, path: str, qualname: str) -> str:
    return f"sym:{repo}:{path}:{qualname}"


def iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") or d == ".github"]
        for fn in filenames:
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            yield rel, full


def _read_text(full: Path) -> str | None:
    try:
        if full.stat().st_size > MAX_FILE_BYTES:
            return None
        data = full.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:2048]:
        return None
    return data.decode("utf-8", "replace")


def _ensure_node(db, node_id: str, kind: str, name: str, meta: dict | None = None):
    db.execute("INSERT OR IGNORE INTO nodes (id, repo, kind, name, qualname, meta) VALUES (?,?,?,?,?,?)",
               (node_id, None, kind, name, name, json.dumps(meta or {})))


def _delete_file_records(db, repo: str, path: str):
    fid = file_id(repo, path)
    prefix = f"sym:{repo}:{path}:"
    db.execute("DELETE FROM edges WHERE src = ? OR substr(src, 1, ?) = ?", (fid, len(prefix), prefix))
    db.execute("DELETE FROM edges WHERE dst = ? OR substr(dst, 1, ?) = ?", (fid, len(prefix), prefix))
    db.execute("DELETE FROM nodes WHERE id = ? OR substr(id, 1, ?) = ?", (fid, len(prefix), prefix))
    db.execute("DELETE FROM refs WHERE repo = ? AND path = ?", (repo, path))
    db.execute("DELETE FROM files WHERE repo = ? AND path = ?", (repo, path))


def index_repo(ws, db, repo_name: str, root: Path, *, full: bool = False, head_sha: str | None = None) -> IndexStats:
    stats = IndexStats(repo=repo_name)
    known = {r["path"]: r["hash"] for r in db.query("SELECT path, hash FROM files WHERE repo = ?", (repo_name,))}
    seen: set[str] = set()
    special: dict[str, str] = {}
    for rel, full_path in iter_files(root):
        lang = language_for(rel)
        is_special = is_manifest(rel) or is_contract(rel) or rel.endswith("CODEOWNERS")
        if not lang and not is_special:
            continue
        text = _read_text(full_path)
        if text is None:
            continue
        stats.scanned += 1
        seen.add(rel)
        if is_special:
            special[rel] = text
        h = sha(text)
        if not full and known.get(rel) == h:
            continue
        stats.changed += 1
        _delete_file_records(db, repo_name, rel)
        try:
            _index_file(db, repo_name, rel, text, lang, h, stats)
        except Exception as e:  # keep indexing other files
            stats.errors.append(f"{rel}: {e}")
    for rel in set(known) - seen:
        _delete_file_records(db, repo_name, rel)
        stats.removed += 1
    _index_special(db, repo_name, special)
    resolve_repo(db, repo_name)
    map_capabilities(ws, db, repo_name)
    db.execute("INSERT OR REPLACE INTO repos (name, path, last_sha, indexed_at) VALUES (?,?,?,?)",
               (repo_name, str(root), head_sha, now_iso()))
    stats.symbols = db.one("SELECT COUNT(*) c FROM nodes WHERE repo = ? AND kind != 'file'", (repo_name,))["c"]
    stats.edges = db.one("SELECT COUNT(*) c FROM edges WHERE repo = ?", (repo_name,))["c"]
    return stats


def _index_file(db, repo: str, rel: str, text: str, lang: str | None, h: str, stats: IndexStats):
    fid = file_id(repo, rel)
    db.execute("INSERT OR REPLACE INTO files (repo, path, hash, language) VALUES (?,?,?,?)", (repo, rel, h, lang or "data"))
    db.execute("INSERT OR REPLACE INTO nodes (id, repo, kind, name, qualname, path, start_line, end_line, hash, meta) "
               "VALUES (?,?,?,?,?,?,?,?,?,?)",
               (fid, repo, "file", posixpath.basename(rel), rel, rel, 1, text.count("\n") + 1, h,
                json.dumps({"language": lang})))
    if not lang:
        return
    pf = parse_source(rel, text, lang)
    node_rows, edge_rows, ref_rows = [], [], []
    qual_to_id = {}
    for s in pf.symbols:
        sid = sym_id(repo, rel, s.qualname)
        qual_to_id[s.qualname] = sid
        node_rows.append((sid, repo, s.kind, s.name, s.qualname, rel, s.start, s.end, s.hash,
                          json.dumps({"docstring": s.docstring, "signature": s.signature, "language": lang})))
        parent = s.qualname.rsplit(".", 1)[0] if "." in s.qualname else None
        parent_id = qual_to_id.get(parent) if parent else None
        edge_rows.append((parent_id or fid, sid, "CONTAINS", repo, "{}"))
    db.executemany("INSERT OR REPLACE INTO nodes (id, repo, kind, name, qualname, path, start_line, end_line, hash, meta)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)", node_rows)
    for r in pf.refs:
        src = qual_to_id.get(r.scope) if r.scope else None
        src = src or fid
        if r.kind in RESOURCE_EDGE:
            prefix = RESOURCE_PREFIX[r.kind]
            rid = f"{prefix}:{r.name}"
            _ensure_node(db, rid, prefix, r.name, r.meta)
            edge_rows.append((src, rid, RESOURCE_EDGE[r.kind], repo, json.dumps({"line": r.line, **r.meta})))
        else:
            ref_rows.append((src, r.name, r.kind, repo, rel, r.line, json.dumps(r.meta)))
    db.executemany("INSERT OR REPLACE INTO edges (src, dst, kind, repo, meta) VALUES (?,?,?,?,?)", edge_rows)
    db.executemany("INSERT INTO refs (src, name, kind, repo, path, line, meta) VALUES (?,?,?,?,?,?,?)", ref_rows)


def _index_special(db, repo: str, special: dict[str, str]):
    """Contracts, manifests and CODEOWNERS (re-derived every run: cheap and keeps links consistent)."""
    db.execute("DELETE FROM edges WHERE repo = ? AND kind IN ('DEFINES','DEPENDS_ON','PROVIDES','OWNED_BY')", (repo,))
    repo_node = f"repo:{repo}"
    db.execute("INSERT OR IGNORE INTO nodes (id, repo, kind, name, qualname) VALUES (?,?,?,?,?)",
               (repo_node, repo, "repo", repo, repo))
    rows = []
    owners_rules: list[tuple[str, list[str]]] = []
    for rel, text in special.items():
        fid = file_id(repo, rel)
        if rel.endswith("CODEOWNERS"):
            owners_rules = parse_codeowners(text)
            continue
        if is_contract(rel):
            for item in parse_contract(rel, text):
                if item.kind in ("endpoint", "grpc", "graphql"):
                    nid = item.name if item.kind != "endpoint" else f"endpoint:{item.name}"
                    _ensure_node(db, nid, "endpoint", item.name, item.meta)
                    rows.append((fid, nid, "DEFINES", repo, json.dumps({"line": item.line, **item.meta})))
                else:
                    nid = f"topic:{item.name}"
                    _ensure_node(db, nid, "topic", item.name, item.meta)
                    kind = "PUBLISHES" if item.kind == "topic_pub" else "SUBSCRIBES"
                    rows.append((fid, nid, kind, repo, json.dumps({"contract": True})))
        if is_manifest(rel):
            man = parse_manifest(rel, text)
            if not man:
                continue
            if man.package_name:
                pid = f"package:{man.ecosystem}:{man.package_name}"
                _ensure_node(db, pid, "package", man.package_name, {"ecosystem": man.ecosystem})
                rows.append((repo_node, pid, "PROVIDES", repo, json.dumps({"manifest": rel})))
            for d in man.deps:
                pid = f"package:{d.ecosystem}:{d.name}"
                _ensure_node(db, pid, "package", d.name, {"ecosystem": d.ecosystem})
                rows.append((repo_node, pid, "DEPENDS_ON", repo, json.dumps({"manifest": rel, "version": d.version})))
    if owners_rules:
        for f in db.query("SELECT path FROM files WHERE repo = ?", (repo,)):
            owners = None
            for pattern, who in owners_rules:
                if codeowners_match(pattern, f["path"]):
                    owners = who
            for o in owners or []:
                oid = f"owner:{o}"
                _ensure_node(db, oid, "owner", o)
                rows.append((file_id(repo, f["path"]), oid, "OWNED_BY", repo, "{}"))
    db.executemany("INSERT OR REPLACE INTO edges (src, dst, kind, repo, meta) VALUES (?,?,?,?,?)", rows)


# ---------------------------------------------------------------------------
# reference resolution
# ---------------------------------------------------------------------------

def _module_to_paths(module: str, from_path: str, lang: str, files: set[str]) -> list[str]:
    cands: list[str] = []
    if lang == "python":
        mod = module.lstrip(".")
        if module.startswith("."):
            base = posixpath.dirname(from_path)
            for _ in range(len(module) - len(mod) - 1):
                base = posixpath.dirname(base)
            mod_path = posixpath.join(base, mod.replace(".", "/")) if mod else base
        else:
            mod_path = mod.replace(".", "/")
        for suffix in (".py", "/__init__.py"):
            target = mod_path + suffix
            cands += [f for f in files if f == target or f.endswith("/" + target)]
    elif lang in ("javascript", "typescript", "tsx"):
        if module.startswith("."):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(from_path), module))
            for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.tsx", "/index.js"):
                if base + ext in files:
                    cands.append(base + ext)
                    break
        elif module.startswith("@/") or module.startswith("~/"):
            tail = module[2:]
            cands += [f for f in files if posixpath.splitext(f)[0].endswith(tail)]
    elif lang == "go":
        parts = module.split("/")
        for k in range(min(4, len(parts)), 0, -1):
            tail = "/".join(parts[-k:])
            hits = [f for f in files if posixpath.dirname(f).endswith(tail) and f.endswith(".go")]
            if hits:
                cands += hits
                break
    elif lang == "java":
        target = module.replace(".", "/") + ".java"
        cands += [f for f in files if f.endswith(target)]
    return cands[:20]


def resolve_repo(db, repo: str) -> None:
    db.execute("DELETE FROM edges WHERE repo = ? AND kind IN ('CALLS','IMPORTS','INSTANTIATES')", (repo,))
    db.execute("DELETE FROM edges WHERE repo = ? AND kind = 'CALLS_REMOTE' AND dst LIKE 'grpc:%'", (repo,))
    files = {r["path"]: r["language"] for r in db.query("SELECT path, language FROM files WHERE repo = ?", (repo,))}
    file_set = set(files)
    by_name: dict[str, list[dict]] = defaultdict(list)
    for n in db.query("SELECT id, repo, path, name, kind FROM nodes WHERE kind IN ('function','method','class')"):
        by_name[n["name"]].append(n)
    grpc_by_method: dict[str, list[str]] = defaultdict(list)
    for n in db.query("SELECT id FROM nodes WHERE id LIKE 'grpc:%'"):
        grpc_by_method[n["id"].rsplit("/", 1)[-1]].append(n["id"])

    refs = db.query("SELECT src, name, kind, path, line, meta FROM refs WHERE repo = ?", (repo,))
    imports: dict[str, set[str]] = defaultdict(set)
    edges = []
    for r in refs:
        if r["kind"] == "import":
            targets = _module_to_paths(r["name"], r["path"], files.get(r["path"], ""), file_set)
            for t in targets:
                imports[r["path"]].add(t)
                edges.append((file_id(repo, r["path"]), file_id(repo, t), "IMPORTS", repo, json.dumps({"line": r["line"]})))
    for r in refs:
        if r["kind"] == "grpc_call":
            for gid in grpc_by_method.get(r["name"], []):
                edges.append((r["src"], gid, "CALLS_REMOTE", repo, json.dumps({"line": r["line"], "grpc": True})))
            continue
        if r["kind"] != "call":
            continue
        cands = by_name.get(r["name"]) or []
        if not cands:
            continue
        scored = []
        for c in cands:
            if c["id"] == r["src"]:
                continue
            if c["repo"] == repo and c["path"] == r["path"]:
                s = 3
            elif c["repo"] == repo and c["path"] in imports.get(r["path"], ()):
                s = 2
            elif c["repo"] == repo:
                s = 1
            else:
                s = 0
            scored.append((s, c))
        if not scored:
            continue
        best = max(s for s, _ in scored)
        top = [c for s, c in scored if s == best]
        if best == 0 and len(top) > 1:
            continue          # ambiguous cross-repo name: skip rather than guess
        if best == 1 and len(top) > 4:
            continue
        conf = {3: 0.95, 2: 0.9, 1: 0.6 if len(top) == 1 else 0.4, 0: 0.3}[best]
        kind = "INSTANTIATES" if top[0]["kind"] == "class" else "CALLS"
        for c in top[:3]:
            edges.append((r["src"], c["id"], kind, repo, json.dumps({"line": r["line"], "confidence": conf})))
    db.executemany("INSERT OR REPLACE INTO edges (src, dst, kind, repo, meta) VALUES (?,?,?,?,?)", edges)


def map_capabilities(ws, db, repo: str) -> None:
    from ..knowledge.business import load_business

    db.execute("DELETE FROM edges WHERE repo = ? AND kind = 'SUPPORTS'", (repo,))
    biz = load_business(ws)
    rows = []
    for cap in biz.capabilities:
        if cap.repos and repo not in cap.repos:
            continue
        cid = f"capability:{cap.id}"
        _ensure_node(db, cid, "capability", cap.name, {"critical": cap.critical})
        for f in db.query("SELECT path FROM files WHERE repo = ?", (repo,)):
            if glob_match(f["path"], cap.paths):
                rows.append((file_id(repo, f["path"]), cid, "SUPPORTS", repo, "{}"))
        for ep in cap.endpoints:
            for n in db.query("SELECT id FROM nodes WHERE kind = 'endpoint' AND name LIKE ?", (f"%{ep}%",)):
                rows.append((n["id"], cid, "SUPPORTS", repo, "{}"))
    db.executemany("INSERT OR REPLACE INTO edges (src, dst, kind, repo, meta) VALUES (?,?,?,?,?)", rows)


def index_all(ws, db, full: bool = False) -> list[IndexStats]:
    out = []
    for r in ws.repos():
        if r.path.exists():
            out.append(index_repo(ws, db, r.name, r.path, full=full))
    return out
