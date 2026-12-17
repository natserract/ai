"""Small shared helpers: hashing, slugs, front-matter, token estimates, time."""
from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import yaml


def sha(text: str | bytes, n: int = 16) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8", "replace")
    return hashlib.sha256(text).hexdigest()[:n]


def slugify(text: str, maxlen: int = 60) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text[:maxlen] or "item"


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def today() -> str:
    return _dt.date.today().isoformat()


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token). Good enough for budgeting."""
    return max(1, len(text) // 4) if text else 0


def truncate_tokens(text: str, max_tokens: int, marker: str = "\n…[dipotong]") -> str:
    if estimate_tokens(text) <= max_tokens:
        return text
    cut = max(0, max_tokens * 4 - len(marker))
    return text[:cut] + marker


def glob_match(path: str, patterns: list[str] | None) -> bool:
    if not patterns:
        return False
    path = path.replace("\\", "/")
    for p in patterns:
        if fnmatch.fnmatch(path, p) or fnmatch.fnmatch(path, p.rstrip("/") + "/*"):
            return True
        # allow "dir/**" style
        if p.endswith("/**") and path.startswith(p[:-3].rstrip("/") + "/"):
            return True
        if "**/" in p and fnmatch.fnmatch(path, p.replace("**/", "*")):
            return True
    return False


FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)


def read_front_matter(text: str) -> tuple[dict[str, Any], str]:
    m = FM_RE.match(text)
    if not m:
        return {}, text
    meta = yaml.safe_load(m.group(1)) or {}
    return meta, m.group(2)


def write_front_matter(meta: dict[str, Any], body: str) -> str:
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n{body.lstrip()}"


def load_yaml(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return default if data is None else data


def dump_yaml(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def parse_json_loose(text: str) -> Any:
    """Parse JSON from an LLM reply that may wrap it in prose or code fences."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        start = text.find(open_c)
        end = text.rfind(close_c)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError("Tidak menemukan JSON valid di output model")


class ReviewLoopError(RuntimeError):
    """A problem the user can fix (config, credentials, remote API). The CLI prints it without a traceback."""


def current_user() -> str:
    return os.environ.get("RL_USER") or os.environ.get("USER") or "unknown"


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
