"""The review pipeline.

ingest → index (incremental) → impact → summaries → sources → capabilities/specs → context bundle →
skills (sub-agents) → security → gates (FP memory, critic, calibration) → questions → OpenSpec draft →
glossary → TL;DR → report → approval queue (+ auto-publish where allowed)
"""
from __future__ import annotations

import contextlib
import datetime as dt
import time
from pathlib import Path
from types import SimpleNamespace

from ..config import Workspace
from ..context.assembler import build_bundle, load_specs, touched_capabilities
from ..db import get_db
from ..gitutil import git as G
from ..gitutil.diff import parse_diff
from ..graph.impact import compute_impact, to_cytoscape
from ..graph.indexer import index_repo
from ..graph.summaries import ensure_summaries
from ..knowledge import glossary as GL
from ..knowledge import openspec, sidecar
from ..knowledge.business import load_business
from ..llm import get_llm
from ..security.scan import run_security
from ..skills.base import load_skills
from ..skills.router import select_skills
from ..skills.runner import dedupe, run_skill
from ..sources.base import SourceDoc
from ..sources.docs import gather_docs
from ..sources.mcp_source import gather_mcp
from ..sources.slack import gather_slack
from ..util import ReviewLoopError, now_iso, slugify, current_user
from . import critic, questions as Q
from .models import ScanContext, ScanTarget
from .report import render_html, render_markdown, report_json, risk_level

TLDR_SYSTEM = ("Tulis TL;DR untuk reviewer (3–5 kalimat, bahasa: {lang}): apa yang berubah, KENAPA (dari deskripsi/diskusi), "
               "ke mana dampaknya, dan tingkat risikonya. Sebut capability bisnis bila relevan. Jangan mengulang daftar temuan. "
               "Jangan mengarang alasan yang tidak ada di konteks; tulis 'alasan tidak dijelaskan' jika memang tidak ada.")
SPEC_SYSTEM = ("Kamu menulis draft OpenSpec change dari sebuah PR. Bahasa prosa: {lang}. Requirement memakai SHALL/MUST "
               "dan minimal satu scenario WHEN/THEN. Hanya requirement yang bisa disimpulkan dari kode/diskusi. "
               "Balas JSON: {{\"proposal\": \"markdown: ## Why / ## What Changes\", \"design\": \"markdown\", "
               "\"tasks\": \"markdown checklist\", \"deltas\": [{{\"capability\": \"id\", \"added\": [{{\"name\": \"...\", "
               "\"text\": \"The system SHALL ...\", \"scenarios\": [{{\"name\": \"...\", \"when\": [\"...\"], \"then\": [\"...\"]}}]}}], "
               "\"modified\": [...], \"removed\": [\"nama requirement\"]}}]}}")
GLOSSARY_SYSTEM = ("Tulis definisi glossary untuk istilah berikut, bahasa: {lang}. Satu kalimat sederhana per istilah, plus "
                   "penjelasan singkat kenapa penting. JANGAN menyebut nama sistem internal atau potongan kode. "
                   "Balas JSON: {{\"terms\": [{{\"term\": \"...\", \"definition\": \"...\", \"explanation\": \"...\", "
                   "\"category\": \"bisnis|teknis|security|internal\", \"level\": \"dasar|menengah|lanjut\"}}]}}")


def _report_name(target: ScanTarget) -> str:
    if target.kind == "github":
        return f"PR-{target.pr}"
    if target.kind == "local":
        return f"LOCAL-{slugify(str(target.head), 40)}"
    return f"PATCH-{slugify(Path(target.patch_path or 'patch').stem, 40)}"


class ScanError(ReviewLoopError):
    pass


def run_scan(ws: Workspace, target: ScanTarget, *, publish_auto: bool = True, reviewer: str | None = None,
             llm=None, enqueue: bool = True, write_report: bool = True, generate_specs: bool = True,
             generate_glossary: bool = True, harness: dict | None = None, status_label: str | None = None) -> ScanContext:
    from ..approval.queue import enqueue_for_scan, auto_publish
    from ..learning.harness import load_harness

    db = get_db(ws.db_path)
    llm = llm or get_llm(ws, db)
    llm.reset_usage()
    t0 = time.time()
    repo_ref = ws.repo(target.repo)
    ctx = ScanContext(ws=ws, db=db, llm=llm, target=target, repo_name=repo_ref.name, repo_github=repo_ref.github,
                      lang=ws.get("language", "id"), reviewer=reviewer or current_user(),
                      harness=harness if harness is not None else load_harness(ws))
    ctx.scan_id = db.insert("scans", {"pr_key": target.key, "repo": repo_ref.name, "status": "running",
                                      "started_at": now_iso(), "base": target.base, "head": target.head})
    db.audit(ctx.reviewer, "scan.start", target.key, {"scan_id": ctx.scan_id, "provider": llm.name})
    try:
        with contextlib.ExitStack() as stack:
            _ingest(ctx, repo_ref, stack)
            _analyse(ctx, publish_auto=publish_auto, enqueue=enqueue, write_report=write_report,
                     generate_specs=generate_specs, generate_glossary=generate_glossary, t0=t0)
    except Exception as e:
        db.update("scans", ctx.scan_id, {"status": "failed", "finished_at": now_iso(),
                                         "meta": {"error": str(e), "warnings": ctx.warnings}})
        db.audit(ctx.reviewer, "scan.failed", target.key, str(e))
        raise
    if status_label:
        db.update("scans", ctx.scan_id, {"status": status_label})
    if publish_auto and enqueue:
        auto_publish(ws, db, ctx.scan_id)
    return ctx


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------

def _ingest(ctx: ScanContext, repo_ref, stack: contextlib.ExitStack) -> None:
    ws, db, target = ctx.ws, ctx.db, ctx.target
    repo_path = repo_ref.path
    docs: list[SourceDoc] = []
    if target.kind == "github":
        from ..sources.github import GitHubClient, gather_pr

        if not repo_ref.github:
            raise ScanError(f"repo '{repo_ref.name}' belum punya field github (owner/repo) di config")
        gh = GitHubClient(repo_ref.github)
        meta, diff_text, docs = gather_pr(gh, int(target.pr))
        ctx.meta.update(meta)
        target.base, target.head = meta.get("base"), meta.get("head")
        head_ref = None
        if G.is_repo(repo_path):
            try:
                head_ref = G.fetch_pr(repo_path, int(target.pr))
            except G.GitError as e:
                ctx.warnings.append(f"gagal fetch PR ke clone lokal: {e}")
        if head_ref:
            ctx.head_root = stack.enter_context(G.worktree(repo_path, head_ref))
        else:
            ctx.warnings.append("kode head PR tidak tersedia lokal: graph memakai index terakhir")
    elif target.kind == "local":
        base = target.base or G.default_base(repo_path)
        head = target.head or "HEAD"
        target.base, target.head = base, head
        diff_text = G.diff(repo_path, base, head)
        head_sha = G.rev_parse(repo_path, head)
        ctx.head_root = stack.enter_context(G.checkout_of(repo_path, head))
        msgs = G.log_messages(repo_path, base, head)
        ctx.meta.update({"title": target.title or (msgs[0].splitlines()[0].split(" ", 1)[-1] if msgs else f"{base}...{head}"),
                         "body": target.body or "\n\n".join(msgs[:10]),
                         "author": target.author or G.git(repo_path, "log", "-1", "--format=%an", head, check=False).strip(),
                         "labels": [], "head": head_sha, "base": base})
        docs += [SourceDoc("commit", f"commit:{i}", f"Commit {m.splitlines()[0][:8]}", m) for i, m in enumerate(msgs[:20])]
    else:  # patch
        diff_text = Path(target.patch_path).read_text(encoding="utf-8", errors="replace")
        ctx.head_root = repo_path
        ctx.meta.update({"title": target.title or Path(target.patch_path).name, "body": target.body or "",
                         "author": target.author or "", "labels": []})
    ctx.diff_text = diff_text
    ctx.diffs = parse_diff(diff_text)
    if not ctx.diffs:
        ctx.warnings.append("diff kosong")
    # base versions (for removed-symbol detection and manifest diffs)
    if target.base and G.is_repo(repo_path):
        for fd in ctx.diffs:
            txt = G.show_file(repo_path, target.base, fd.old_path or fd.path)
            if txt is not None:
                ctx.base_texts[fd.old_path or fd.path] = txt
    ctx.sources = docs
    db.update("scans", ctx.scan_id, {"title": ctx.meta.get("title"), "author": ctx.meta.get("author"),
                                     "base": target.base, "head": target.head})


# ---------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------

def _analyse(ctx: ScanContext, *, publish_auto: bool, enqueue: bool, write_report: bool, generate_specs: bool,
             generate_glossary: bool, t0: float) -> None:
    ws, db, llm = ctx.ws, ctx.db, ctx.llm

    # 1. graph: index head (incremental) + make sure other repos are indexed once
    if ctx.head_root:
        st = index_repo(ws, db, ctx.repo_name, Path(ctx.head_root), head_sha=ctx.meta.get("head"))
        ctx.warnings += [f"index: {e}" for e in st.errors[:5]]
    indexed = {r["name"] for r in db.query("SELECT name FROM repos")}
    for r in ws.repos():
        if r.name not in indexed and r.path.exists():
            index_repo(ws, db, r.name, r.path)
    stale = sidecar.check_stale(ws, db)
    if stale:
        ctx.warnings.append("spec perlu review ulang (kode berubah): " + ", ".join(f"{c}/{s}" for c, s in stale))

    # 2. impact
    ctx.impact = compute_impact(db, ctx.repo_name, ctx.diffs, max_hops=int(ws.get("graph.max_hops", 3)),
                                base_texts=ctx.base_texts)
    ensure_summaries(ws, db, llm, [c["id"] for c in ctx.impact.changed] + [a.id for a in ctx.impact.affected[:30]],
                     lang=ctx.lang, limit=int(ws.get("graph.max_summaries_per_scan", 40)))

    # 3. knowledge: capabilities, specs, author OpenSpec change(s), glossary
    ctx.capabilities = touched_capabilities(ctx)
    if ctx.head_root:
        shim = SimpleNamespace(openspec_dir=Path(ctx.head_root) / "openspec")
        for cid in openspec.changes_in_paths([fd.path for fd in ctx.diffs]):
            ch = openspec.read_change(shim, cid)
            if ch:
                ctx.pr_changes.append(ch)
        if ctx.pr_changes:
            ctx.capabilities = touched_capabilities(ctx)
    ctx.specs = load_specs(ws, ctx.capabilities)
    ctx.terms = GL.load_terms(ws)

    # 4. more sources (docs, Slack, MCP), stored with retention
    biz = load_business(ws)
    cap_names = [biz.capability(c).name for c in ctx.capabilities if biz.capability(c)]
    query = " ".join([ctx.meta.get("title") or "", *[(c["name"] or "") for c in ctx.impact.changed[:10]], *cap_names])
    ctx.sources += gather_docs(ws, query)
    try:
        ctx.sources += gather_slack(ws, query)
    except Exception as e:
        ctx.warnings.append(f"Slack: {e}")
    mcp_docs, mcp_err = gather_mcp(ws, query)
    ctx.sources += mcp_docs
    ctx.warnings += mcp_err
    expires = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=int(ws.get("retention_days", 30)))).replace(microsecond=0).isoformat()
    db.executemany("INSERT INTO sources (scan_id, kind, ref, url, title, text, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                   [(ctx.scan_id, s.kind, s.ref, s.url, s.title, s.text[:20000], now_iso(), expires) for s in ctx.sources])
    db.purge_expired()

    # 5. context bundle (L0–L3 within budget)
    ctx.bundle = build_bundle(ctx)

    # 6. skills
    skills = load_skills(ws, ctx.harness)
    selected = select_skills(skills, ctx)
    ctx.skills_run = [f"{s.name} ({why})" for s, why in selected]
    findings = []
    for skill, _why in selected:
        if skill.kind == "findings":
            findings += run_skill(skill, ctx)
        elif skill.kind == "security" and ws.get("security.enabled", True):
            try:
                findings += run_security(ctx)
            except Exception as e:
                ctx.warnings.append(f"security: {e}")
    findings = dedupe(findings)
    ctx.findings = critic.run_gates(ctx, findings)

    # 7. clarifying questions
    try:
        ctx.questions += Q.llm_questions(ctx)
    except Exception as e:
        ctx.warnings.append(f"questions: {e}")
    ctx.questions = Q.finalize(ctx, ctx.questions)

    # 8. OpenSpec: author change → sidecar draft; otherwise draft change by the agent
    names = {s.name for s, _ in selected}
    changed_ids = [c["id"] for c in ctx.impact.changed if c["kind"] != "file"]
    for ch in ctx.pr_changes:
        for d in ch.deltas:
            for r in d.added + d.modified:
                sidecar.set_requirement(ws, d.capability, r.slug, status="draft", confidence=0.7,
                                        sources=[ctx.target.key, f"openspec/changes/{ch.id}"], change=ch.id)
                sidecar.link_code(ws, db, d.capability, r.slug, changed_ids)
    if generate_specs and "spec-writer" in names and not ctx.pr_changes and ctx.impact.changed:
        _draft_spec_change(ctx, changed_ids)

    # 9. glossary
    if generate_glossary and "glossary-extractor" in names:
        _glossary_drafts(ctx, biz)
    texts = [(" ".join(f"{f.title} {f.body} {f.why} {f.cwe or ''}" for f in ctx.findings if f.status == "draft"), 3.0),
             (ctx.meta.get("body") or "", 1.5), (ctx.diff_text[:50000], 1.0)]
    ctx.report_terms = GL.pick_terms_for_report(ws, db, [t for t in ctx.terms if t.status == "verified"],
                                                text_by_weight=texts, reviewer=ctx.reviewer,
                                                max_terms=int(ws.get("thresholds.max_terms", 5)))

    # 10. TL;DR + risk
    ctx.risk = risk_level(ctx)
    sev_counts = {}
    for f in ctx.findings:
        if f.status == "draft" and f.visibility == "publish":
            sev_counts[f.severity] = sev_counts.get(f.severity, 0) + 1
    res = llm.complete("tldr", TLDR_SYSTEM.format(lang=ctx.lang),
                       ctx.bundle.text(("diff", "graph", "spec", "discussion", "business")) +
                       f"\n\nRisiko terhitung: {ctx.risk}. Ringkasan temuan: {sev_counts}",
                       cache_prefix=ctx.bundle.cache_prefix, max_tokens=600,
                       hints={"title": ctx.meta.get("title"), "lang": ctx.lang,
                              "changed": [c["qualname"] or c["name"] for c in ctx.impact.changed],
                              "n_files": len(ctx.diffs), "affected_count": ctx.impact.affected_count,
                              "repos": ctx.impact.repos, "findings": sev_counts, "risk": ctx.risk,
                              "capabilities": cap_names})
    ctx.tldr = res.text.strip()

    # 11. persist findings + questions
    for f in ctx.findings:
        f.id = db.insert("findings", {"scan_id": ctx.scan_id, "skill": f.skill, "severity": f.severity, "category": f.category,
                                      "path": f.path, "line": f.line, "title": f.title, "body": f.body, "evidence": f.evidence,
                                      "why": f.why, "suggestion": f.suggestion, "confidence": f.confidence,
                                      "status": f.status, "fingerprint": f.fingerprint, "visibility": f.visibility,
                                      "meta": {**f.meta, "cwe": f.cwe}, "created_at": now_iso()})
    for q in ctx.questions:
        q.id = db.insert("questions", {"scan_id": ctx.scan_id, "recipient": q.recipient, "role": q.role,
                                       "capability": q.capability, "text": q.text, "options": q.options,
                                       "status": "pending", "fingerprint": q.fingerprint, "channel": q.channel,
                                       "created_at": now_iso(), "meta": {"reason": q.reason, "confidence": q.confidence,
                                                                         "strict": q.strict_approval}})

    # 12. report
    report_path = None
    if write_report:
        name = _report_name(ctx.target)
        md = render_markdown(ctx)
        rdir = ws.path("reports")
        rdir.mkdir(parents=True, exist_ok=True)
        report_path = rdir / f"{name}.md"
        report_path.write_text(md, encoding="utf-8")
        (rdir / f"{name}.html").write_text(render_html(md, ctx.meta.get("title") or name, ctx.lang), encoding="utf-8")
        (rdir / f"{name}.json").write_text(report_json(ctx), encoding="utf-8")

    # 13. approval queue
    if enqueue:
        from ..approval.queue import enqueue_for_scan

        enqueue_for_scan(ctx)

    db.update("scans", ctx.scan_id, {
        "status": "done", "risk": ctx.risk, "tldr": ctx.tldr, "finished_at": now_iso(),
        "duration_s": round(time.time() - t0, 2), "tokens_in": llm.usage.input_tokens,
        "tokens_out": llm.usage.output_tokens, "cost_usd": llm.cost_usd(),
        "report_path": str(report_path) if report_path else None,
        "meta": {"impact": ctx.impact.summary_dict(), "graph": to_cytoscape(ctx.impact), "skills": ctx.skills_run, "warnings": ctx.warnings,
                 "url": ctx.meta.get("url"), "spec_change": ctx.spec_change_id, "capabilities": ctx.capabilities,
                 "budget": ctx.bundle.budget, "usage_by_task": llm.usage.by_task, "security": ctx.security,
                 "terms": [t.slug for t in ctx.report_terms], "provider": llm.name,
                 "context_dropped": len(ctx.bundle.dropped)}})
    db.audit(ctx.reviewer, "scan.done", ctx.target.key, {"scan_id": ctx.scan_id, "findings": len(ctx.findings),
                                                         "risk": ctx.risk})


def _draft_spec_change(ctx: ScanContext, changed_ids: list[str]) -> None:
    ws, db = ctx.ws, ctx.db
    cap = ctx.capabilities[0] if ctx.capabilities else "general"
    data, _ = ctx.llm.complete_json("spec_change", SPEC_SYSTEM.format(lang=ctx.lang),
                                    ctx.bundle.text(("diff", "graph", "spec", "discussion", "business")),
                                    cache_prefix=ctx.bundle.cache_prefix, max_tokens=2500,
                                    hints={"title": ctx.meta.get("title"), "lang": ctx.lang, "capability": cap,
                                           "changed_symbols": [c["qualname"] or c["name"] for c in ctx.impact.changed],
                                           "affected": [f"{a.name} ({a.repo})" for a in ctx.impact.affected[:20]]})
    if not isinstance(data, dict) or not data.get("proposal"):
        return
    change_id = f"rl-{slugify(_report_name(ctx.target), 50)}"
    deltas = openspec.deltas_from_json(data.get("deltas") or [])
    openspec.write_change(ws, change_id, proposal=data["proposal"], design=data.get("design", ""),
                          tasks=data.get("tasks", ""), deltas=deltas)
    ctx.spec_change_id = change_id
    for d in deltas:
        for r in d.added + d.modified:
            sidecar.set_requirement(ws, d.capability, r.slug, status="draft", confidence=0.5,
                                    sources=[ctx.target.key], change=change_id)
            sidecar.link_code(ws, db, d.capability, r.slug, changed_ids)


def _glossary_drafts(ctx: ScanContext, biz) -> None:
    domain = [c.name for c in biz.capabilities] + [j for c in biz.capabilities for j in c.journeys]
    # prose only (PR description, discussion, findings) — code tokens are not glossary material
    prose = [s.text for s in ctx.sources if s.kind in ("pr", "comment", "review", "issue", "slack")]
    texts = [ctx.meta.get("body") or "", *prose,
             "\n".join(f"{f.title} {f.body} {f.why} {f.cwe or ''}" for f in ctx.findings)]
    cands = GL.extract_candidates(texts, ctx.terms, domain)
    if not cands:
        return
    data, _ = ctx.llm.complete_json("glossary_define", GLOSSARY_SYSTEM.format(lang=ctx.lang), "\n".join(f"- {c}" for c in cands),
                                    fast=True, hints={"terms": cands, "lang": ctx.lang})
    for item in (data or {}).get("terms", []) if isinstance(data, dict) else []:
        if not isinstance(item, dict) or not item.get("term"):
            continue
        term = GL.new_draft(item["term"], item.get("definition", ""), category=item.get("category", "teknis"),
                            level=item.get("level", "menengah"), explanation=item.get("explanation", ""),
                            source=ctx.target.key)
        if GL.get_term(ctx.ws, term.slug):
            continue
        GL.save_term(ctx.ws, term)
        ctx.glossary_drafts.append(term.slug)
