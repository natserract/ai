"""Static public glossary site: only `visibility: public` + `status: verified` entries that pass the leak check."""
from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

from ..approval.publishers import internal_names
from ..knowledge.glossary import leak_check, load_terms
from ..mdlite import to_html

CSS = """body{font:16px/1.65 system-ui,-apple-system,Segoe UI,sans-serif;max-width:820px;margin:40px auto;padding:0 20px;color:#1f2937}
a{color:#1d4ed8}code{background:#f3f4f6;padding:1px 4px;border-radius:4px}pre{background:#f9fafb;padding:12px;overflow:auto}
.meta{color:#6b7280;font-size:14px}.tag{display:inline-block;border:1px solid #d1d5db;border-radius:999px;padding:0 8px;margin-right:6px;font-size:13px}
input{width:100%;padding:10px;font-size:16px;border:1px solid #d1d5db;border-radius:8px;margin:12px 0 20px}
li{margin:6px 0}"""


def _page(title: str, body: str, depth: int) -> str:
    up = "../" * depth
    return (f"<!DOCTYPE html><html lang=\"id\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" "
            f"content=\"width=device-width,initial-scale=1\"><title>{html.escape(title)}</title>"
            f"<link rel=\"stylesheet\" href=\"{up}style.css\"></head><body>{body}</body></html>")


def build_site(ws, db, out_dir: Path) -> dict:
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    (out_dir / "style.css").write_text(CSS, encoding="utf-8")
    names = internal_names(ws, db)
    published, skipped = [], []
    terms = [t for t in load_terms(ws) if t.visibility == "public" and t.status == "verified"]
    for t in terms:
        issues = leak_check(t, names)
        if issues:
            skipped.append({"slug": t.slug, "issues": issues})
            continue
        published.append(t)
    title = ws.get("glossary.site_title", "Glossary")
    slugs = {t.slug for t in published}
    for t in published:
        tags = "".join(f'<span class="tag">{html.escape(x)}</span>' for x in (t.category, t.level, *t.cwe))
        related = ", ".join(f'<a href="../{r}/">{html.escape(r)}</a>' for r in t.related if r in slugs)
        refs = "".join(f'<li><a href="{html.escape(u)}" rel="noopener">{html.escape(u)}</a></li>' for u in t.references)
        body = (f'<p><a href="../">← {html.escape(title)}</a></p><h1>{html.escape(t.term)}</h1>'
                f'<p class="meta">{tags}</p>'
                + (f'<p class="meta">Juga disebut: {html.escape(", ".join(t.aliases))}</p>' if t.aliases else "")
                + to_html(t.body)
                + (f'<p class="meta"><em>EN:</em> {html.escape(t.definition_en)}</p>' if t.definition_en else "")
                + (f"<h2>Terkait</h2><p>{related}</p>" if related else "")
                + (f"<h2>Referensi</h2><ul>{refs}</ul>" if refs else "")
                + (f'<p class="meta">Terakhir ditinjau: {html.escape(t.last_reviewed)}</p>' if t.last_reviewed else ""))
        d = out_dir / t.slug
        d.mkdir()
        (d / "index.html").write_text(_page(t.term, body, 1), encoding="utf-8")
    index = [{"slug": t.slug, "term": t.term, "aliases": t.aliases, "definition": t.definition, "category": t.category}
             for t in sorted(published, key=lambda x: x.term.lower())]
    (out_dir / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    items = "".join(f'<li data-q="{html.escape((t["term"] + " " + " ".join(t["aliases"])).lower())}">'
                    f'<a href="{t["slug"]}/"><strong>{html.escape(t["term"])}</strong></a> — {html.escape(t["definition"])}</li>'
                    for t in index)
    script = ("<script>const q=document.getElementById('q');q.addEventListener('input',()=>{const v=q.value.toLowerCase();"
              "document.querySelectorAll('li[data-q]').forEach(li=>{li.style.display=li.dataset.q.includes(v)||li.textContent"
              ".toLowerCase().includes(v)?'':'none'})})</script>")
    body = (f"<h1>{html.escape(title)}</h1><p class=\"meta\">{len(index)} istilah. Dibuat dari review kode oleh ReviewLoop.</p>"
            f"<input id=\"q\" placeholder=\"Cari istilah…\" autofocus><ul>{items}</ul>{script}")
    (out_dir / "index.html").write_text(_page(title, body, 0), encoding="utf-8")
    return {"published": len(published), "skipped": skipped, "out": str(out_dir)}
