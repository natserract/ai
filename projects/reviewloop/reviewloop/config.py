"""Workspace + configuration.

A *workspace* is a directory that holds `.reviewloop/` (config, business/org model,
glossary, lessons, skills, reports) and `openspec/` (behaviour specs). It can be the
root of one repo, or a separate "knowledge" directory that lists several repos.
"""
from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .util import ReviewLoopError, dump_yaml, load_yaml

DEFAULTS: dict[str, Any] = {
    "language": "id",              # bahasa laporan lokal & dashboard
    "comment_language": "id",      # bahasa GitHub comment (bisa "en" untuk tim lintas negara)
    "bilingual_summary": False,    # ringkasan bahasa ibu + detail teknis bahasa Inggris
    "llm": {
        "provider": "anthropic",   # anthropic | gemini | openai | offline
        "model": None,             # default mengikuti provider; wajib diisi untuk openai
        "fast_model": None,        # default mengikuti provider
        "critic_model": None,      # default = model
        "max_tokens": 4096,
        "base_url": None,          # untuk provider openai-compatible
        "price_per_mtok": {"input": None, "output": None},  # isi agar biaya per PR terhitung
        "agentic": True,           # izinkan navigasi agentic (tool use) jika provider mendukung
        "max_agent_steps": 8,
    },
    "repos": [],                   # [{name, path, github: "owner/repo"}]; kosong = root workspace
    "graph": {"max_hops": 3, "summaries": True, "max_summaries_per_scan": 40},
    "thresholds": {
        "business_confidence": 0.7,
        "finding_min_confidence": 0.5,
        "max_questions": 3,
        "max_terms": 5,
        "max_findings": 15,
        "fp_suppress_after": 2,
        "low_precision_category": 0.3,
        "low_precision_min_samples": 5,
    },
    "budget": {
        "total_tokens": 60000,
        "slots": {"diff": 0.35, "graph": 0.20, "spec": 0.20, "discussion": 0.15, "business": 0.10},
    },
    "sources": {
        "github": {"enabled": True},
        "slack": {"enabled": False, "channels": [], "lookback_days": 30, "max_messages": 200},
        "docs": {"paths": ["README.md", "docs", "adr"]},
        "mcp": [],                 # [{name, command, args, env, tools:[{tool, args:{query:"{query}"}}]}]
    },
    "approval": {
        # Aksi yang boleh dilonggarkan (auto) setelah acceptance rate stabil.
        "auto": {"summary_comment": False, "inline_minor": False, "inline_nit": False, "author_question": False},
        "auto_min_acceptance": 0.7,
        "senior_roles": ["ceo", "cto", "cfo", "coo", "vp", "head", "director"],
    },
    "security": {
        "enabled": True,
        "use_osv_api": True,
        "epss_kev": True,
        "semgrep_config": "auto",
        "external_tools": ["osv-scanner", "gitleaks", "semgrep", "trivy"],
    },
    "glossary": {"public_base_url": "", "site_title": "Glossary"},
    "retention_days": 30,
    "outbox_when_no_token": True,  # tulis ke .reviewloop/outbox/ jika token GitHub/Slack tidak ada
}


def home_dir() -> Path:
    return Path(os.environ.get("RL_HOME", Path.home() / ".reviewloop"))


def load_env_file() -> None:
    """Load `<home>/.env` into the environment; variables that are already exported win.

    The scanned project's own .env is never read: it holds that app's secrets, not ours.
    """
    path = home_dir() / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"""\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(?:"([^"]*)"|'([^']*)'|(.*?))\s*(?:(?<=\s)#.*)?$""", line)
        if not m:
            continue
        value = next((g for g in m.groups()[1:] if g is not None), "")
        if value:
            os.environ.setdefault(m.group(1), value)


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class RepoRef:
    name: str
    path: Path
    github: str | None = None  # "owner/repo"


@dataclass
class Workspace:
    root: Path
    config: dict[str, Any] = field(default_factory=dict)

    # ---- paths -------------------------------------------------------
    @property
    def rl_dir(self) -> Path:
        return self.root / ".reviewloop"

    @property
    def openspec_dir(self) -> Path:
        return self.root / "openspec"

    @property
    def home(self) -> Path:
        p = home_dir()
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def db_path(self) -> Path:
        override = self.config.get("db_path")
        if override:
            return Path(override).expanduser()
        return self.home / "db.sqlite"

    @property
    def cache_dir(self) -> Path:
        p = self.home / "cache"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def path(self, *parts: str) -> Path:
        return self.rl_dir.joinpath(*parts)

    # ---- repos -------------------------------------------------------
    def repos(self) -> list[RepoRef]:
        items = self.config.get("repos") or []
        if not items:
            return [RepoRef(name=self.root.name, path=self.root, github=None)]
        out = []
        for r in items:
            p = Path(r["path"]).expanduser()
            if not p.is_absolute():
                p = (self.root / p).resolve()
            out.append(RepoRef(name=r.get("name") or p.name, path=p, github=r.get("github")))
        return out

    def repo(self, name: str | None) -> RepoRef:
        repos = self.repos()
        if name is None:
            return repos[0]
        for r in repos:
            if r.name == name or r.github == name:
                return r
        raise ReviewLoopError(f"Repo '{name}' tidak ada di config.repos")

    # ---- config access ----------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.config
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


def find_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).resolve()
    for p in [start, *start.parents]:
        if (p / ".reviewloop").is_dir():
            return p
    return start


def load_workspace(root: Path | str | None = None) -> Workspace:
    root_path = Path(root).resolve() if root else find_root()
    user_cfg = load_yaml(root_path / ".reviewloop" / "config.yaml", {}) or {}
    cfg = _deep_merge(DEFAULTS, user_cfg)
    if os.environ.get("RL_OFFLINE") == "1":
        cfg["llm"]["provider"] = "offline"
    return Workspace(root=root_path, config=cfg)


def save_config(ws: Workspace, cfg: dict[str, Any]) -> None:
    dump_yaml(ws.rl_dir / "config.yaml", cfg)
