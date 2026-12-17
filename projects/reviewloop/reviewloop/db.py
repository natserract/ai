"""SQLite storage: code graph, scans, findings, questions, approvals, feedback, audit log."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .util import now_iso

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS repos (
  name TEXT PRIMARY KEY, path TEXT, github TEXT, last_sha TEXT, indexed_at TEXT
);
CREATE TABLE IF NOT EXISTS files (
  repo TEXT, path TEXT, hash TEXT, language TEXT, PRIMARY KEY (repo, path)
);
CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY, repo TEXT, kind TEXT, name TEXT, qualname TEXT, path TEXT,
  start_line INTEGER, end_line INTEGER, hash TEXT, summary TEXT, summary_hash TEXT,
  meta TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_nodes_name ON nodes(name);
CREATE INDEX IF NOT EXISTS idx_nodes_path ON nodes(repo, path);
CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
CREATE TABLE IF NOT EXISTS edges (
  src TEXT, dst TEXT, kind TEXT, repo TEXT, meta TEXT DEFAULT '{}',
  PRIMARY KEY (src, dst, kind)
);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, kind);
CREATE INDEX IF NOT EXISTS idx_edges_repo ON edges(repo);
CREATE TABLE IF NOT EXISTS refs (
  src TEXT, name TEXT, kind TEXT, repo TEXT, path TEXT, line INTEGER, meta TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_refs_src ON refs(src);
CREATE INDEX IF NOT EXISTS idx_refs_repo_path ON refs(repo, path);

CREATE TABLE IF NOT EXISTS scans (
  id INTEGER PRIMARY KEY AUTOINCREMENT, pr_key TEXT, repo TEXT, base TEXT, head TEXT,
  title TEXT, author TEXT, status TEXT, risk TEXT, tldr TEXT,
  started_at TEXT, finished_at TEXT, duration_s REAL,
  tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0, cost_usd REAL,
  report_path TEXT, meta TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id INTEGER, skill TEXT, severity TEXT,
  category TEXT, path TEXT, line INTEGER, title TEXT, body TEXT, evidence TEXT, why TEXT,
  suggestion TEXT, confidence REAL, status TEXT, fingerprint TEXT, visibility TEXT DEFAULT 'publish',
  meta TEXT DEFAULT '{}', created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_findings_scan ON findings(scan_id);
CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id INTEGER, recipient TEXT, role TEXT,
  capability TEXT, text TEXT, options TEXT, answer TEXT, status TEXT, fingerprint TEXT,
  channel TEXT, created_at TEXT, answered_at TEXT, meta TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id INTEGER, kind TEXT, tier TEXT,
  payload TEXT, status TEXT, approver TEXT, decided_at TEXT, edit_diff TEXT,
  result TEXT, created_at TEXT, ref_type TEXT, ref_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_actions_status ON actions(status);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, actor TEXT, action TEXT, target TEXT, detail TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, finding_id INTEGER, reaction TEXT, reason TEXT,
  actor TEXT, ts TEXT
);
CREATE TABLE IF NOT EXISTS fp_patterns (
  id INTEGER PRIMARY KEY AUTOINCREMENT, skill TEXT, category TEXT, path_glob TEXT,
  title_key TEXT, count INTEGER DEFAULT 1, created_at TEXT, updated_at TEXT,
  UNIQUE (skill, category, path_glob, title_key)
);
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id INTEGER, kind TEXT, ref TEXT, url TEXT,
  title TEXT, text TEXT, summary TEXT, created_at TEXT, expires_at TEXT
);
CREATE TABLE IF NOT EXISTS term_progress (
  reviewer TEXT, term TEXT, understood INTEGER DEFAULT 1, ts TEXT, PRIMARY KEY (reviewer, term)
);
CREATE TABLE IF NOT EXISTS llm_cache (
  key TEXT PRIMARY KEY, value TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS harness_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, label TEXT, split TEXT, metrics TEXT, ts TEXT
);
CREATE TABLE IF NOT EXISTS scan_context (
  scan_id INTEGER, item TEXT, layer TEXT, PRIMARY KEY (scan_id, item)
);
"""


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    # ---- low level ---------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return cur

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self.conn.executemany(sql, [tuple(r) for r in rows])
            self.conn.commit()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, row: dict[str, Any]) -> int:
        row = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in row.items()}
        cols = ", ".join(row)
        qs = ", ".join("?" for _ in row)
        cur = self.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", row.values())
        return int(cur.lastrowid)

    def update(self, table: str, row_id: int, changes: dict[str, Any]) -> None:
        changes = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in changes.items()}
        sets = ", ".join(f"{k} = ?" for k in changes)
        self.execute(f"UPDATE {table} SET {sets} WHERE id = ?", [*changes.values(), row_id])

    # ---- audit -------------------------------------------------------
    def audit(self, actor: str, action: str, target: str = "", detail: Any = "") -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False, default=str)
        self.execute(
            "INSERT INTO audit_log (ts, actor, action, target, detail) VALUES (?,?,?,?,?)",
            (now_iso(), actor, action, target, detail),
        )

    # ---- retention ---------------------------------------------------
    def purge_expired(self) -> int:
        cur = self.execute("DELETE FROM sources WHERE expires_at IS NOT NULL AND expires_at < ?", (now_iso(),))
        return cur.rowcount


_DBS: dict[str, DB] = {}


def get_db(path: Path) -> DB:
    key = str(Path(path).resolve())
    if key not in _DBS:
        _DBS[key] = DB(Path(path))
    return _DBS[key]


def loads(value: str | None, default: Any = None) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default
