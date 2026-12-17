"""Human-approval queue. Every outbound action goes through here.

Tiers
  strict      always needs a human (blocker/major findings, questions to senior people or other teams,
              spec archive/verify, glossary verify/publish, adopting harness lessons)
  loosenable  needs a human unless config approval.auto.<flag> is on AND the measured acceptance rate is
              high enough (summary comment, minor/nit inline comments, questions to the PR author)
There is no action that approves or merges a PR.
"""
from __future__ import annotations

import difflib
import json

from ..db import loads
from ..util import now_iso

AUTO_FLAG = {"summary_comment": "summary_comment", "inline_minor": "inline_minor", "inline_nit": "inline_nit",
             "author_question": "author_question"}


def _enqueue(db, scan_id: int | None, kind: str, tier: str, payload: dict, auto_flag: str | None = None,
             ref_type: str | None = None, ref_id: int | None = None) -> int:
    return db.insert("actions", {"scan_id": scan_id, "kind": kind, "tier": tier,
                                 "payload": {**payload, "auto_flag": auto_flag}, "status": "pending",
                                 "created_at": now_iso(), "ref_type": ref_type, "ref_id": ref_id})


def enqueue_for_scan(ctx) -> list[int]:
    from ..review.report import render_markdown, inline_comment_body

    db, ws = ctx.db, ctx.ws
    ids = []
    is_pr = ctx.target.kind == "github"
    lang = ws.get("comment_language", ctx.lang)
    if is_pr:
        body = render_markdown(ctx, lang=lang, for_github=True)
        ids.append(_enqueue(db, ctx.scan_id, "summary_comment", "loosenable",
                            {"repo": ctx.repo_github, "pr": ctx.target.pr, "body": body}, "summary_comment"))
    for f in ctx.findings:
        if f.status != "draft" or f.visibility != "publish" or not is_pr or f.severity == "info" or not (f.path and f.line):
            continue
        tier, flag = ("strict", None) if f.severity in ("blocker", "major") else (
            "loosenable", "inline_minor" if f.severity == "minor" else "inline_nit")
        ids.append(_enqueue(db, ctx.scan_id, "inline_comment", tier,
                            {"repo": ctx.repo_github, "pr": ctx.target.pr, "commit": ctx.meta.get("head"),
                             "path": f.path, "line": f.line, "body": inline_comment_body(f, lang, ws, ctx.terms),
                             "severity": f.severity, "title": f.title}, flag, "finding", f.id))
    for q in ctx.questions:
        tier, flag = ("strict", None) if q.strict_approval else ("loosenable", "author_question")
        ids.append(_enqueue(db, ctx.scan_id, "question", tier,
                            {"repo": ctx.repo_github, "pr": ctx.target.pr, "channel": q.channel, "recipient": q.recipient,
                             "text": q.text, "options": q.options, "role": q.role}, flag, "question", q.id))
    from ..knowledge.openspec import read_change

    change = read_change(ws, ctx.spec_change_id) if ctx.spec_change_id else None
    if change and any(not d.empty for d in change.deltas):
        ids.append(_enqueue(db, ctx.scan_id, "spec_archive", "strict",
                            {"change_id": ctx.spec_change_id, "note": "Archive setelah PR merge dan isi spec diperiksa."}))
    for ch in ctx.pr_changes:
        items = [{"capability": d.capability, "slug": r.slug, "name": r.name} for d in ch.deltas for r in d.added + d.modified]
        if items:
            ids.append(_enqueue(db, ctx.scan_id, "spec_verify", "strict", {"change_id": ch.id, "requirements": items}))
    for slug in ctx.glossary_drafts:
        ids.append(_enqueue(db, ctx.scan_id, "glossary_verify", "strict", {"slug": slug}))
    db.audit("reviewloop", "actions.enqueued", ctx.target.key, {"scan_id": ctx.scan_id, "count": len(ids)})
    return ids


def acceptance_rate(db) -> tuple[float | None, int]:
    rows = db.query("SELECT reaction FROM feedback")
    good = sum(1 for r in rows if r["reaction"] in ("accepted", "approved", "edited"))
    bad = sum(1 for r in rows if r["reaction"] in ("dismissed", "rejected"))
    n = good + bad
    return (round(good / n, 2) if n else None), n


def can_auto(ws, db, action: dict) -> bool:
    if action["tier"] != "loosenable":
        return False
    flag = loads(action["payload"], {}).get("auto_flag")
    if not flag or not ws.get(f"approval.auto.{flag}", False):
        return False
    rate, n = acceptance_rate(db)
    return rate is not None and n >= 10 and rate >= float(ws.get("approval.auto_min_acceptance", 0.7))


def auto_publish(ws, db, scan_id: int) -> list[int]:
    from .publishers import publish

    done = []
    for a in db.query("SELECT * FROM actions WHERE scan_id = ? AND status = 'pending'", (scan_id,)):
        if can_auto(ws, db, a):
            db.update("actions", a["id"], {"status": "approved", "approver": "auto", "decided_at": now_iso()})
            db.audit("auto", "action.auto_approved", f"action:{a['id']}", {"kind": a["kind"]})
            publish(ws, db, a["id"])
            done.append(a["id"])
    return done


def pending(db, limit: int = 200) -> list[dict]:
    rows = db.query("SELECT a.*, s.pr_key FROM actions a LEFT JOIN scans s ON s.id = a.scan_id WHERE a.status = 'pending' "
                    "ORDER BY CASE a.tier WHEN 'strict' THEN 0 ELSE 1 END, a.id LIMIT ?", (limit,))
    for r in rows:
        r["payload"] = loads(r["payload"], {})
    return rows


def get_action(db, action_id: int) -> dict | None:
    a = db.one("SELECT * FROM actions WHERE id = ?", (action_id,))
    if a:
        a["payload"] = loads(a["payload"], {})
    return a


def approve(ws, db, action_id: int, approver: str, edited_body: str | None = None, publish_now: bool = True) -> dict:
    from ..learning.feedback import record_feedback
    from .publishers import publish

    a = get_action(db, action_id)
    if not a:
        raise ValueError(f"aksi {action_id} tidak ada")
    if a["status"] != "pending":
        raise ValueError(f"aksi {action_id} berstatus {a['status']}, bukan pending")
    payload = a["payload"]
    edit_diff = None
    field = "body" if "body" in payload else ("text" if "text" in payload else None)
    if edited_body is not None and field and edited_body.strip() != (payload.get(field) or "").strip():
        edit_diff = "".join(difflib.unified_diff((payload.get(field) or "").splitlines(True),
                                                 edited_body.splitlines(True), "draft", "edited"))
        payload[field] = edited_body
    db.update("actions", action_id, {"status": "approved", "approver": approver, "decided_at": now_iso(),
                                     "payload": payload, "edit_diff": edit_diff})
    db.audit(approver, "action.approved", f"action:{action_id}", {"kind": a["kind"], "edited": bool(edit_diff)})
    if a["ref_type"] == "finding" and a["ref_id"]:
        record_feedback(db, a["ref_id"], "edited" if edit_diff else "approved", "", approver)
        db.update("findings", a["ref_id"], {"status": "approved"})
    result = publish(ws, db, action_id) if publish_now else {"status": "approved"}
    return result


def reject(ws, db, action_id: int, approver: str, reason: str = "") -> None:
    from ..learning.feedback import record_feedback

    a = get_action(db, action_id)
    if not a or a["status"] != "pending":
        raise ValueError(f"aksi {action_id} tidak pending")
    db.update("actions", action_id, {"status": "rejected", "approver": approver, "decided_at": now_iso(),
                                     "result": reason})
    db.audit(approver, "action.rejected", f"action:{action_id}", {"kind": a["kind"], "reason": reason})
    if a["ref_type"] == "finding" and a["ref_id"]:
        record_feedback(db, a["ref_id"], "dismissed", reason, approver)
        db.update("findings", a["ref_id"], {"status": "dismissed"})
    if a["ref_type"] == "question" and a["ref_id"]:
        db.update("questions", a["ref_id"], {"status": "rejected"})
    if a["kind"] == "glossary_verify":
        from ..knowledge.glossary import get_term

        t = get_term(ws, a["payload"].get("slug"))
        if t and t.path and t.status == "draft":
            t.path.unlink()


def enqueue_glossary_publish(ws, db, slug: str) -> int:
    return _enqueue(db, None, "glossary_publish", "strict", {"slug": slug})


def enqueue_lesson(db, lesson_id: str, summary: dict) -> int:
    return _enqueue(db, None, "adopt_lesson", "strict", {"lesson_id": lesson_id,
                                                          "summary": json.loads(json.dumps(summary, default=str))})
