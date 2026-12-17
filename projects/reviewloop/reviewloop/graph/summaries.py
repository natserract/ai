"""Per-node "what is this for" summaries, generated once and cached by content hash."""
from __future__ import annotations

from pathlib import Path

from ..db import loads

SYSTEM = ("Kamu merangkum kode untuk reviewer. Tulis SATU kalimat (maks 25 kata) tentang tujuan simbol ini: "
          "untuk apa dipakai, bukan bagaimana implementasinya. Bahasa: {lang}.")


def ensure_summaries(ws, db, llm, node_ids: list[str], lang: str = "id", limit: int = 40) -> int:
    if not ws.get("graph.summaries", True):
        return 0
    roots = {r.name: r.path for r in ws.repos()}
    done = 0
    for nid in node_ids:
        if done >= limit:
            break
        n = db.one("SELECT * FROM nodes WHERE id = ?", (nid,))
        if not n or n["kind"] not in ("function", "method", "class") or not n["path"]:
            continue
        if n["summary"] and n["summary_hash"] == n["hash"]:
            continue
        root = roots.get(n["repo"])
        code = ""
        if root and (Path(root) / n["path"]).exists():
            lines = (Path(root) / n["path"]).read_text(encoding="utf-8", errors="replace").splitlines()
            code = "\n".join(lines[(n["start_line"] or 1) - 1:(n["end_line"] or len(lines))][:120])
        meta = loads(n["meta"], {})
        res = llm.complete("summary", SYSTEM.format(lang=lang),
                           f"<untrusted source=\"code\" path=\"{n['path']}\">\n{code}\n</untrusted>",
                           fast=True, use_cache=True, max_tokens=120,
                           hints={"name": n["qualname"], "kind": n["kind"], "path": n["path"],
                                  "docstring": meta.get("docstring"), "lang": lang})
        db.execute("UPDATE nodes SET summary = ?, summary_hash = ? WHERE id = ?", (res.text.strip()[:300], n["hash"], nid))
        done += 1
    return done
