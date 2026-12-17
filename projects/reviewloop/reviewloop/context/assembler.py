"""Layered context assembly (L0–L4) within a token budget.

L0  system map + team rules            → cached prompt prefix, always present
L1  capability: specs, business, glossary, dossier, verified facts
L2  module/symbol summaries of the blast radius
L3  changed code + diff hunks
L4  raw files / history / old threads  → not preloaded; reachable through agent tools
"""
from __future__ import annotations

from pathlib import Path

from ..knowledge import openspec, sidecar
from ..knowledge.business import business_context_text, load_business, load_org
from ..knowledge.dossier import load_dossier, system_map
from ..knowledge.glossary import find_mentions
from ..util import estimate_tokens
from .compaction import SLOTS, Bundle, Item, allocate, distill, pack, render_slot
from .redact import redact


def _code_of(root: Path | None, path: str, start: int, end: int, max_lines: int = 80) -> str:
    if not root:
        return ""
    p = root / path
    if not p.exists():
        return ""
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    seg = lines[max(0, start - 1):min(end, start - 1 + max_lines)]
    return "\n".join(f"{i}: {l}" for i, l in enumerate(seg, start))


def build_bundle(ctx) -> Bundle:
    ws, db, llm = ctx.ws, ctx.db, ctx.llm
    lang = ctx.lang
    items: list[Item] = []
    counter = [0]

    def nid() -> str:
        counter[0] += 1
        return f"S{counter[0]}"

    # ---- L3: diff + changed code ------------------------------------------
    changed_paths = {c["path"] for c in ctx.impact.changed} if ctx.impact else set()
    for fd in ctx.diffs:
        patch, _ = redact(fd.patch_text(), pii=False)
        prio = 3.0 if fd.path in changed_paths else 2.2
        if fd.path.endswith((".lock", "-lock.json", ".sum")):
            prio = 0.5
        items.append(Item(nid(), "diff", "L3", f"diff {fd.path} ({fd.status})", patch, prio, fd.path))
    for c in (ctx.impact.changed if ctx.impact else [])[:25]:
        if c["kind"] == "file":
            continue
        code, _ = redact(_code_of(ctx.head_root, c["path"], c["start_line"] or 1, c["end_line"] or 1), pii=False)
        if code:
            items.append(Item(nid(), "diff", "L3", f"kode {c['qualname']}", code, 2.5, c["id"]))

    # ---- L2: impact + summaries --------------------------------------------
    if ctx.impact:
        imp = ctx.impact
        lines = [f"Simbol berubah: {', '.join((c['qualname'] or c['name']) for c in imp.changed[:30])}"]
        if imp.removed_symbols:
            lines.append("Simbol DIHAPUS: " + ", ".join(r["qualname"] for r in imp.removed_symbols))
        cross = imp.cross_repo_consumers()
        if cross:
            lines.append("Consumer lintas repo: " + "; ".join(f"{a.name} ({a.repo}/{a.path}, via {a.via})" for a in cross[:15]))
        for k, v in imp.resources.items():
            if v:
                lines.append(f"{k}: {', '.join(v[:15])}")
        if imp.owners:
            lines.append("Pemilik: " + ", ".join(imp.owners))
        lines.append(f"Total terdampak: {imp.affected_count} (repo: {', '.join(imp.repos)})")
        items.append(Item(nid(), "graph", "L2", "ringkasan dampak", "\n".join(lines), 3.5, "impact"))
        summ = []
        for a in imp.affected[:40]:
            n = db.one("SELECT summary FROM nodes WHERE id = ?", (a.id,))
            s = (n or {}).get("summary") or ""
            summ.append(f"- {a.name} [{a.repo}/{a.path}:{a.line}] hop {a.hops} via {a.via}{': ' + s if s else ''}")
        if summ:
            items.append(Item(nid(), "graph", "L2", "simbol terdampak", "\n".join(summ), 2.0, "affected"))
        for c in imp.changed[:20]:
            n = db.one("SELECT summary FROM nodes WHERE id = ?", (c["id"],))
            if n and n.get("summary"):
                items.append(Item(nid(), "graph", "L2", f"tujuan {c['qualname']}", n["summary"], 2.4, c["id"]))

    # ---- L1: specs, PR change, dossiers -----------------------------------
    for ch in ctx.pr_changes:
        txt = f"PROPOSAL:\n{ch.proposal}\n\nDESIGN:\n{ch.design}\n\nDELTA:\n" + "\n".join(d.render() for d in ch.deltas)
        items.append(Item(nid(), "spec", "L1", f"OpenSpec change dari author: {ch.id}", txt, 4.0,
                          f"openspec/changes/{ch.id}", kind="pr"))
    for spec in ctx.specs:
        meta = sidecar.load_meta(ws, spec.capability)
        rows = []
        for r in spec.requirements:
            st = meta["requirements"].get(r.slug, {}).get("status", "draft")
            rows.append(f"[{st}] {r.render()}")
        items.append(Item(nid(), "spec", "L1", f"spec {spec.capability}", "\n".join(rows), 3.0,
                          f"openspec/specs/{spec.capability}/spec.md"))
    for cap in ctx.capabilities:
        d = load_dossier(ws, cap)
        if d:
            items.append(Item(nid(), "spec", "L1", f"dossier {cap}", d, 1.5, f".reviewloop/dossiers/{cap}.md"))

    # ---- discussion & sources ----------------------------------------------
    prio = {"pr": 4.0, "issue": 2.6, "review": 2.2, "comment": 2.0, "slack": 1.6, "mcp": 1.6, "doc": 1.2, "commit": 1.0}
    for s in ctx.sources:
        text, _ = redact(s.text or "")
        if s.kind in ("comment", "review", "slack", "issue") and estimate_tokens(text) > 400:
            text = distill(llm, text, lang=lang, title=s.title)
        if not text.strip():
            continue
        items.append(Item(nid(), "discussion", "L1" if s.kind == "pr" else "L4", s.title, text,
                          prio.get(s.kind, 1.0), s.url or s.ref, kind="github" if s.kind in ("comment", "review", "commit")
                          else s.kind))

    # ---- business, org, glossary, facts ------------------------------------
    biz = load_business(ws)
    btxt = business_context_text(biz, ctx.capabilities, lang)
    if btxt:
        items.append(Item(nid(), "business", "L1", "konteks bisnis", btxt, 3.0, "business.yaml"))
    org = load_org(ws)
    raci = [r for r in org.raci if r.get("capability") in ctx.capabilities]
    if raci:
        items.append(Item(nid(), "business", "L1", "RACI", "\n".join(
            f"- {r['capability']}: R={r.get('responsible')} A={r.get('accountable')} C={r.get('consulted')}" for r in raci),
            1.5, "org.yaml"))
    facts = []
    for cap in ctx.capabilities:
        for f in sidecar.load_meta(ws, cap).get("facts", []):
            if f.get("status") == "verified":
                facts.append(f"- ({cap}) {f['text']}")
    if facts:
        items.append(Item(nid(), "business", "L1", "fakta terverifikasi", "\n".join(facts), 2.8, "meta"))
    if ctx.terms:
        blob = "\n".join(i.text for i in items[:60])
        mentioned = find_mentions(ctx.terms, blob)
        defs = [f"- {t.term}: {t.definition}" for t in ctx.terms if t.slug in mentioned and t.definition][:15]
        if defs:
            items.append(Item(nid(), "business", "L1", "glossary", "\n".join(defs), 1.0, "glossary"))

    # ---- budget -----------------------------------------------------------------
    total = int(ws.get("budget.total_tokens", 60000))
    ratios = (ctx.harness.get("budget") or {}).get("slots") or ws.get("budget.slots")
    demand = {s: sum(i.tokens for i in items if i.slot == s) for s in SLOTS}
    alloc = allocate(total, ratios, demand)
    chosen_all, dropped_all, slots = [], [], {}
    for s in SLOTS:
        chosen, dropped = pack([i for i in items if i.slot == s], alloc[s])
        chosen_all += chosen
        dropped_all += dropped
        slots[s] = render_slot(chosen)

    rules = "\n".join(f"- {r}" for r in (ctx.harness.get("global_rules") or []))
    prefix = system_map(ws, db)
    if rules:
        prefix += "\n\n# Aturan tim (harness)\n" + rules
    citations = {i.id: i.ref for i in chosen_all}
    bundle = Bundle(cache_prefix=prefix, slots=slots, citations=citations, items=chosen_all, dropped=dropped_all,
                    budget=alloc)
    if ctx.scan_id:
        rows = set()
        for it in chosen_all:
            if it.ref:
                rows.add((ctx.scan_id, it.ref, it.layer))
        if ctx.impact:
            for a in ctx.impact.affected[:40]:
                if a.path:
                    rows.add((ctx.scan_id, a.path, "L2"))
        db.executemany("INSERT OR IGNORE INTO scan_context (scan_id, item, layer) VALUES (?,?,?)", rows)
    return bundle


def touched_capabilities(ctx) -> list[str]:
    caps = [c["id"] for c in (ctx.impact.capabilities if ctx.impact else [])]
    biz = load_business(ctx.ws)
    for fd in ctx.diffs:
        for c in biz.for_path(fd.path, ctx.repo_name):
            if c.id not in caps:
                caps.append(c.id)
    for ch in ctx.pr_changes:
        for d in ch.deltas:
            if d.capability not in caps:
                caps.append(d.capability)
    # requirements linked to changed code through sidecar code_refs
    changed_ids = {c["id"] for c in (ctx.impact.changed if ctx.impact else [])}
    for cap, data in sidecar.all_meta(ctx.ws).items():
        for req in data["requirements"].values():
            if changed_ids & set(req.get("code_refs") or []) and cap not in caps:
                caps.append(cap)
    return caps


def load_specs(ws, caps: list[str]) -> list:
    out = []
    for c in caps:
        s = openspec.read_spec(ws, c)
        if s:
            out.append(s)
    return out
