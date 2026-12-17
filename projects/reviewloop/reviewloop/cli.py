"""ReviewLoop CLI."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_env_file, load_workspace
from .db import get_db, loads
from .util import ReviewLoopError, current_user


def _ws(args):
    return load_workspace(args.root)


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str) if not isinstance(obj, str) else obj)


# ---------------------------------------------------------------------------
def cmd_init(args):
    from .scaffold import init_workspace

    root = Path(args.root or ".").resolve()
    created = init_workspace(root, force=args.force)
    print("Workspace siap di", root)
    for c in created:
        print("  +", c)
    print("\nLangkah berikut: isi .reviewloop/business.yaml dan org.yaml, lalu `reviewloop index`.")


def cmd_index(args):
    from .graph.indexer import index_repo

    ws = _ws(args)
    db = get_db(ws.db_path)
    for r in ws.repos():
        if args.repo and r.name != args.repo:
            continue
        st = index_repo(ws, db, r.name, r.path, full=args.full)
        print(f"{r.name}: {st.scanned} file dipindai, {st.changed} berubah, {st.removed} dihapus, "
              f"{st.symbols} simbol, {st.edges} edge" + (f", {len(st.errors)} error" if st.errors else ""))
        for e in st.errors[:10]:
            print("   !", e)
    if args.dossiers:
        from .knowledge.dossier import build_all_dossiers

        for p in build_all_dossiers(ws, db):
            print("  dossier:", p.relative_to(ws.root))


def cmd_scan(args):
    from .review.engine import run_scan
    from .review.models import ScanTarget

    ws = _ws(args)
    if args.offline:
        ws.config["llm"]["provider"] = "offline"
    if args.lang:
        ws.config["language"] = args.lang
    if args.pr:
        target = ScanTarget(kind="github", repo=args.repo, pr=args.pr)
    elif args.patch:
        target = ScanTarget(kind="patch", repo=args.repo, patch_path=args.patch, title=args.title)
    else:
        target = ScanTarget(kind="local", repo=args.repo, base=args.base, head=args.head, title=args.title)
    ctx = run_scan(ws, target, publish_auto=not args.no_auto, reviewer=args.reviewer)
    live = [f for f in ctx.findings if f.status == "draft" and f.visibility == "publish"]
    print(f"\nScan #{ctx.scan_id} — {ctx.target.key}")
    print(f"Risiko: {ctx.risk} · temuan: {len(live)} (+{len(ctx.findings) - len(live)} tersembunyi) · "
          f"pertanyaan: {len(ctx.questions)} · terdampak: {ctx.impact.affected_count}")
    print(f"Skill: {', '.join(ctx.skills_run)}")
    print(f"\nTL;DR: {ctx.tldr}\n")
    scan = get_db(ws.db_path).one("SELECT report_path FROM scans WHERE id = ?", (ctx.scan_id,))
    if scan and scan["report_path"]:
        print("Laporan:", scan["report_path"])
    pending = get_db(ws.db_path).one("SELECT COUNT(*) c FROM actions WHERE scan_id = ? AND status = 'pending'", (ctx.scan_id,))
    print(f"Menunggu approval: {pending['c']} aksi  →  `reviewloop queue` atau dashboard")
    for w in ctx.warnings:
        print("  catatan:", w)


def cmd_impact(args):
    from .gitutil import git as G
    from .gitutil.diff import parse_diff
    from .graph.impact import compute_impact, to_mermaid
    from .graph.indexer import index_repo

    ws = _ws(args)
    db = get_db(ws.db_path)
    repo = ws.repo(args.repo)
    base = args.base or G.default_base(repo.path)
    head = args.head or "HEAD"
    with G.checkout_of(repo.path, head) as head_root:   # graph must reflect the head being analysed
        index_repo(ws, db, repo.name, head_root)
        diffs = parse_diff(G.diff(repo.path, base, head))
        base_texts = {fd.old_path or fd.path: G.show_file(repo.path, base, fd.old_path or fd.path) or "" for fd in diffs}
        imp = compute_impact(db, repo.name, diffs, base_texts=base_texts)
    if args.mermaid:
        print(to_mermaid(imp))
    else:
        _print(imp.summary_dict())


def cmd_queue(args):
    from .approval.queue import pending

    ws = _ws(args)
    rows = pending(get_db(ws.db_path))
    if not rows:
        print("Tidak ada aksi yang menunggu approval.")
    for a in rows:
        p = a["payload"]
        desc = p.get("title") or p.get("text") or p.get("slug") or p.get("change_id") or p.get("lesson_id") or ""
        print(f"#{a['id']:<5} [{a['tier']:<10}] {a['kind']:<16} {a.get('pr_key') or '':<28} {str(desc)[:70]}")


def cmd_show(args):
    from .approval.queue import get_action

    ws = _ws(args)
    a = get_action(get_db(ws.db_path), args.id)
    if not a:
        sys.exit(f"aksi {args.id} tidak ada")
    _print(a)


def cmd_approve(args):
    from .approval.queue import approve

    ws = _ws(args)
    edited = Path(args.edit).read_text(encoding="utf-8") if args.edit else None
    res = approve(ws, get_db(ws.db_path), args.id, args.as_user or current_user(), edited)
    print(f"Aksi #{args.id}: {res['status']} — {res.get('result')}")


def cmd_reject(args):
    from .approval.queue import reject

    ws = _ws(args)
    reject(ws, get_db(ws.db_path), args.id, args.as_user or current_user(), args.reason or "")
    print(f"Aksi #{args.id} ditolak.")


def cmd_feedback(args):
    from .learning.feedback import record_feedback

    ws = _ws(args)
    record_feedback(get_db(ws.db_path), args.finding, args.reaction, args.reason or "", args.as_user or current_user())
    print("Feedback dicatat.")


def cmd_sync(args):
    from .learning.feedback import sync_github_feedback

    ws = _ws(args)
    _print(sync_github_feedback(ws, get_db(ws.db_path), args.scan))


def cmd_answer(args):
    from .learning.feedback import answer_question

    ws = _ws(args)
    res = answer_question(ws, get_db(ws.db_path), args.id, args.answer, args.as_user or current_user())
    print(f"Jawaban disimpan sebagai fakta terverifikasi di capability '{res['capability']}'.")


def cmd_spec(args):
    from .knowledge import openspec, sidecar

    ws = _ws(args)
    db = get_db(ws.db_path)
    if args.action == "list":
        for s in openspec.list_specs(ws):
            meta = sidecar.load_meta(ws, s.capability)
            print(f"{s.capability}: {len(s.requirements)} requirement")
            for r in s.requirements:
                print(f"   [{meta['requirements'].get(r.slug, {}).get('status', 'draft'):<12}] {r.name}")
        for c in openspec.list_changes(ws):
            print(f"change {c.id}: " + ", ".join(f"{d.capability}(+{len(d.added)} ~{len(d.modified)} -{len(d.removed)})" for d in c.deltas))
    elif args.action == "stale":
        _print(sidecar.check_stale(ws, db))
    elif args.action == "verify":
        if len(args.args) != 2:
            sys.exit("pakai: reviewloop spec verify <capability> <requirement-slug>")
        _print(sidecar.verify_requirement(ws, args.args[0], args.args[1], args.as_user or current_user()))
    elif args.action == "archive":
        sys.exit("Archive hanya lewat approval queue (aksi spec_archive). Jalankan `reviewloop queue`.")


def cmd_glossary(args):
    from .approval.queue import enqueue_glossary_publish
    from .knowledge import glossary as GL

    ws = _ws(args)
    db = get_db(ws.db_path)
    if args.action == "list":
        for t in GL.load_terms(ws):
            print(f"{t.slug:<28} {t.status:<9} {t.visibility:<9} {t.definition[:70]}")
    elif args.action == "show":
        t = GL.get_term(ws, args.args[0])
        print(t.path.read_text(encoding="utf-8") if t and t.path else "tidak ada")
    elif args.action == "understood":
        for slug in args.args:
            GL.mark_understood(db, args.as_user or current_user(), slug)
        print("Ditandai sudah paham:", ", ".join(args.args))
    elif args.action == "publish":
        for slug in args.args:
            print(f"Aksi glossary_publish #{enqueue_glossary_publish(ws, db, slug)} menunggu approval")
    elif args.action == "build-site":
        from .publicsite.build import build_site

        out = Path(args.args[0] if args.args else ws.root / "glossary-site")
        _print(build_site(ws, db, out))


def cmd_dossier(args):
    from .knowledge.dossier import build_all_dossiers, build_dossier

    ws = _ws(args)
    db = get_db(ws.db_path)
    paths = [build_dossier(ws, db, args.capability)] if args.capability else build_all_dossiers(ws, db)
    for p in paths:
        print(p.relative_to(ws.root))


def cmd_security(args):
    from .security.scan import full_dependency_scan

    ws = _ws(args)
    repo = ws.repo(args.repo)
    _print(full_dependency_scan(ws, get_db(ws.db_path), repo.name, repo.path))


def cmd_replay(args):
    from .learning.replay import run_replay

    ws = _ws(args)
    if args.offline:
        ws.config["llm"]["provider"] = "offline"
    res = run_replay(ws, split=args.split)
    _print({k: v for k, v in res.items() if k != "per_case"} if not args.verbose else res)


def cmd_harness(args):
    from .approval.queue import enqueue_lesson
    from .learning import harness as H
    from .learning.replay import run_replay
    from .llm import get_llm

    ws = _ws(args)
    if args.offline:
        ws.config["llm"]["provider"] = "offline"
    db = get_db(ws.db_path)
    if args.action == "show":
        _print(H.load_harness(ws))
    elif args.action == "propose":
        last = db.one("SELECT metrics FROM harness_runs WHERE kind = 'replay' ORDER BY id DESC LIMIT 1")
        edits = H.propose(ws, db, get_llm(ws, db), loads(last["metrics"], {}) if last else None)
        for e in edits:
            print("-", H.describe_edit(e), f"  [{e.get('evidence', '')}]")
        if not edits:
            print("Belum ada usulan (butuh feedback reviewer atau hasil replay).")
    elif args.action == "improve":
        last = db.one("SELECT metrics FROM harness_runs WHERE kind = 'replay' ORDER BY id DESC LIMIT 1")
        edits = H.propose(ws, db, get_llm(ws, db), loads(last["metrics"], {}) if last else None)
        if not edits:
            print("Belum ada usulan edit.")
            return
        summary = H.probe_and_compose(ws, edits, run_replay=lambda h, split: run_replay(ws, split=split, harness=h,
                                                                                         label="probe", record=False))
        if summary.get("lesson"):
            aid = enqueue_lesson(db, summary["lesson"], {"baseline_f1": summary["baseline_f1"],
                                                         "heldout": summary.get("heldout")})
            print(f"Lesson '{summary['lesson']}' diusulkan → aksi adopt_lesson #{aid} menunggu approval.")
        else:
            print("Tidak ada edit yang lolos probe/compose.", summary.get("rejected_reason", ""))
        print(f"Baseline F1 (train): {summary['baseline_f1']}")
        for c in summary["candidates"]:
            print(f"  {'✓' if c['kept'] else '✗'} F1 {c['f1']}: {H.describe_edit(c['edit'])}")


def cmd_metrics(args):
    from .learning.metrics import compute

    ws = _ws(args)
    _print(compute(ws, get_db(ws.db_path)))


def cmd_audit(args):
    ws = _ws(args)
    for r in get_db(ws.db_path).query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (args.limit,)):
        print(f"{r['ts']} {r['actor']:<12} {r['action']:<24} {r['target']:<28} {r['detail'][:80]}")


def cmd_dashboard(args):
    import uvicorn

    from .dashboard.app import create_app

    ws = _ws(args)
    print(f"Dashboard: http://{args.host}:{args.port}")
    uvicorn.run(create_app(ws), host=args.host, port=args.port, log_level="warning")


# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="reviewloop", description="Smart learning loop untuk PR review.")
    p.add_argument("--root", help="folder workspace (default: cari .reviewloop/ ke atas dari cwd)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="buat .reviewloop/ dan openspec/")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("index", help="bangun/perbarui code graph (inkremental)")
    s.add_argument("--repo")
    s.add_argument("--full", action="store_true")
    s.add_argument("--dossiers", action="store_true", help="bangun feature dossier setelah index")
    s.set_defaults(fn=cmd_index)

    s = sub.add_parser("scan", help="review sebuah PR / range commit / patch")
    s.add_argument("--repo")
    s.add_argument("--pr", type=int, help="nomor PR GitHub")
    s.add_argument("--base")
    s.add_argument("--head")
    s.add_argument("--patch")
    s.add_argument("--title")
    s.add_argument("--lang")
    s.add_argument("--reviewer")
    s.add_argument("--offline", action="store_true", help="tanpa LLM (heuristik saja)")
    s.add_argument("--no-auto", action="store_true", help="jangan auto-publish aksi yang dilonggarkan")
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("impact", help="tampilkan peta dampak base...head")
    s.add_argument("--repo")
    s.add_argument("--base")
    s.add_argument("--head")
    s.add_argument("--mermaid", action="store_true")
    s.set_defaults(fn=cmd_impact)

    s = sub.add_parser("queue", help="daftar aksi yang menunggu approval")
    s.set_defaults(fn=cmd_queue)
    s = sub.add_parser("show", help="detail aksi")
    s.add_argument("id", type=int)
    s.set_defaults(fn=cmd_show)
    s = sub.add_parser("approve", help="setujui (dan publikasikan) aksi")
    s.add_argument("id", type=int)
    s.add_argument("--edit", help="file berisi teks hasil edit")
    s.add_argument("--as", dest="as_user")
    s.set_defaults(fn=cmd_approve)
    s = sub.add_parser("reject", help="tolak aksi")
    s.add_argument("id", type=int)
    s.add_argument("--reason")
    s.add_argument("--as", dest="as_user")
    s.set_defaults(fn=cmd_reject)

    s = sub.add_parser("feedback", help="catat feedback untuk temuan")
    s.add_argument("finding", type=int)
    s.add_argument("reaction", choices=["accepted", "dismissed", "edited", "approved"])
    s.add_argument("--reason")
    s.add_argument("--as", dest="as_user")
    s.set_defaults(fn=cmd_feedback)
    s = sub.add_parser("sync-feedback", help="ambil reaksi/balasan dari GitHub untuk sebuah scan")
    s.add_argument("scan", type=int)
    s.set_defaults(fn=cmd_sync)
    s = sub.add_parser("answer", help="jawab clarifying question")
    s.add_argument("id", type=int)
    s.add_argument("answer")
    s.add_argument("--as", dest="as_user")
    s.set_defaults(fn=cmd_answer)

    s = sub.add_parser("spec", help="OpenSpec + status sidecar")
    s.add_argument("action", choices=["list", "stale", "verify", "archive"])
    s.add_argument("args", nargs="*")
    s.add_argument("--as", dest="as_user")
    s.set_defaults(fn=cmd_spec)

    s = sub.add_parser("glossary", help="glossary edukatif")
    s.add_argument("action", choices=["list", "show", "understood", "publish", "build-site"])
    s.add_argument("args", nargs="*")
    s.add_argument("--as", dest="as_user")
    s.set_defaults(fn=cmd_glossary)

    s = sub.add_parser("dossier", help="bangun feature dossier")
    s.add_argument("capability", nargs="?")
    s.set_defaults(fn=cmd_dossier)

    s = sub.add_parser("security", help="scan CVE seluruh dependency repo")
    s.add_argument("--repo")
    s.set_defaults(fn=cmd_security)

    s = sub.add_parser("replay", help="evaluasi pada replay set")
    s.add_argument("action", choices=["run"])
    s.add_argument("--split", choices=["train", "heldout"])
    s.add_argument("--offline", action="store_true")
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("harness", help="Propose–Probe–Compose")
    s.add_argument("action", choices=["show", "propose", "improve"])
    s.add_argument("--offline", action="store_true")
    s.set_defaults(fn=cmd_harness)

    s = sub.add_parser("metrics", help="metrik RFC")
    s.set_defaults(fn=cmd_metrics)
    s = sub.add_parser("audit", help="audit log")
    s.add_argument("--limit", type=int, default=40)
    s.set_defaults(fn=cmd_audit)
    s = sub.add_parser("dashboard", help="jalankan dashboard lokal")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_dashboard)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    load_env_file()
    try:
        args.fn(args)
    except ReviewLoopError as e:
        sys.exit(f"error: {e}")
    except BrokenPipeError:  # e.g. `reviewloop glossary list | head`
        import os

        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)


if __name__ == "__main__":
    main()
