"""Feature dossiers (.reviewloop/dossiers/<capability>.md) and the L0 system map."""
from __future__ import annotations

from pathlib import Path

from ..graph.query import cross_repo_links
from ..util import today, estimate_tokens, truncate_tokens
from . import openspec, sidecar
from .business import load_business, load_org


def dossier_path(ws, cap_id: str) -> Path:
    return ws.path("dossiers", f"{cap_id}.md")


def build_dossier(ws, db, cap_id: str, lang: str = "id") -> Path:
    biz = load_business(ws)
    org = load_org(ws)
    cap = biz.capability(cap_id)
    cid = f"capability:{cap_id}"
    files = db.query("SELECT n.repo, n.path FROM edges e JOIN nodes n ON n.id = e.src WHERE e.dst = ? AND e.kind = 'SUPPORTS' "
                     "AND n.kind = 'file'", (cid,))
    file_ids = [f"file:{f['repo']}:{f['path']}" for f in files]
    syms = []
    for f in files:
        syms += db.query("SELECT id, repo, qualname, path, summary FROM nodes WHERE repo = ? AND path = ? AND kind IN "
                         "('function','method','class')", (f["repo"], f["path"]))
    sym_ids = [s["id"] for s in syms] + file_ids
    def rel(kinds: tuple[str, ...]):
        if not sym_ids:
            return []
        q = (f"SELECT DISTINCT e.kind, e.dst, s.repo, s.qualname FROM edges e JOIN nodes s ON s.id = e.src "
             f"WHERE e.src IN ({','.join('?' * len(sym_ids))}) AND e.kind IN ({','.join('?' * len(kinds))})")
        return db.query(q, [*sym_ids, *kinds])
    exposes = rel(("EXPOSES", "DEFINES"))
    data = rel(("READS", "WRITES"))
    events = rel(("PUBLISHES", "SUBSCRIBES"))
    remote = rel(("CALLS_REMOTE",))
    consumers = []
    for e in exposes:
        consumers += db.query("SELECT s.repo, s.qualname, s.path FROM edges x JOIN nodes s ON s.id = x.src "
                              "WHERE x.dst = ? AND x.kind = 'CALLS_REMOTE'", (e["dst"],))
    owners = sorted({r["name"] for r in db.query(
        f"SELECT DISTINCT o.name FROM edges e JOIN nodes o ON o.id = e.dst WHERE e.kind = 'OWNED_BY' AND e.src IN "
        f"({','.join('?' * len(file_ids))})", file_ids)}) if file_ids else []
    spec = openspec.read_spec(ws, cap_id)
    meta = sidecar.load_meta(ws, cap_id)
    past = db.query("SELECT f.title, f.severity, f.path, s.pr_key FROM findings f JOIN scans s ON s.id = f.scan_id "
                    "WHERE f.status IN ('accepted','published') ORDER BY f.id DESC LIMIT 200")
    paths = {f["path"] for f in files}
    past = [p for p in past if p["path"] in paths][:10]

    L = []
    L.append(f"# Dossier: {cap.name if cap else cap_id}")
    L.append(f"_Diperbarui {today()} oleh ReviewLoop._\n")
    if cap:
        L.append(f"{cap.description}\n")
        if cap.critical:
            L.append("**Capability kritis.**\n")
        if cap.journeys:
            L.append("Journeys: " + ", ".join(cap.journeys) + "\n")
    L.append("## Titik masuk")
    L += [f"- `{e['dst'].split(':', 1)[1]}` → `{e['qualname']}` ({e['repo']})" for e in exposes] or ["- (belum terdeteksi)"]
    L.append("\n## Alur antar-service")
    L += [f"- `{c['qualname']}` ({c['repo']}) memanggil endpoint capability ini" for c in consumers] or ["- (tidak ada consumer lintas repo terdeteksi)"]
    L += [f"- `{r['qualname']}` ({r['repo']}) → `{r['dst'].split(':', 1)[1]}`" for r in remote]
    L.append("\n## Data dan event")
    L += [f"- {d['kind'].lower()} `{d['dst'].split(':', 1)[1]}` oleh `{d['qualname']}`" for d in data + events] or ["- (tidak terdeteksi)"]
    L.append("\n## Spec")
    if spec and spec.requirements:
        for r in spec.requirements:
            st = meta["requirements"].get(r.slug, {}).get("status", "draft")
            L.append(f"- {r.name} — `{st}`")
    else:
        L.append("- (belum ada spec OpenSpec)")
    if meta.get("facts"):
        L.append("\n## Fakta terverifikasi")
        L += [f"- {f['text']} _(sumber: {f['source']})_" for f in meta["facts"] if f.get("status") == "verified"]
    L.append("\n## Pemilik")
    raci = next((r for r in org.raci if r.get("capability") == cap_id), None)
    L += [f"- {o}" for o in owners] or ["- (CODEOWNERS tidak ditemukan)"]
    if raci:
        L.append(f"- RACI: R={raci.get('responsible')}, A={raci.get('accountable')}")
    L.append("\n## Simbol utama")
    L += [f"- `{s['qualname']}` ({s['repo']}/{s['path']}){': ' + s['summary'] if s.get('summary') else ''}" for s in syms[:25]]
    L.append("\n## Temuan masa lalu")
    L += [f"- [{p['severity']}] {p['title']} ({p['pr_key']})" for p in past] or ["- (belum ada)"]
    p = dossier_path(ws, cap_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    return p


def load_dossier(ws, cap_id: str) -> str | None:
    p = dossier_path(ws, cap_id)
    return p.read_text(encoding="utf-8") if p.exists() else None


def build_all_dossiers(ws, db) -> list[Path]:
    return [build_dossier(ws, db, c.id) for c in load_business(ws).capabilities]


def system_map(ws, db, max_tokens: int = 1500) -> str:
    """L0: compact map of repos, exposed endpoints, cross-repo contracts and capabilities."""
    biz = load_business(ws)
    L = ["# Peta sistem (L0)"]
    for r in db.query("SELECT name FROM repos ORDER BY name"):
        n_files = db.one("SELECT COUNT(*) c FROM files WHERE repo = ?", (r["name"],))["c"]
        eps = db.query("SELECT DISTINCT e.dst FROM edges e JOIN nodes s ON s.id = e.src WHERE s.repo = ? AND e.kind = 'EXPOSES' "
                       "LIMIT 12", (r["name"],))
        L.append(f"- repo `{r['name']}`: {n_files} file; expose: " + (", ".join(e["dst"].split(":", 1)[1] for e in eps) or "-"))
    links = cross_repo_links(db, limit=30)
    if links:
        L.append("## Kontrak lintas repo")
        for l in links:
            rel = "; ".join(f"{k.lower()}: {', '.join(v)}" for k, v in l["relations"].items())
            L.append(f"- `{l['resource']}` — {rel}")
    if biz.capabilities:
        L.append("## Capability")
        for c in biz.capabilities:
            L.append(f"- {c.id}{' [kritis]' if c.critical else ''}: {c.name}")
    text = "\n".join(L)
    return truncate_tokens(text, max_tokens) if estimate_tokens(text) > max_tokens else text
