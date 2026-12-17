"""Executors for approved actions. Without tokens, GitHub/Slack actions go to .reviewloop/outbox/."""
from __future__ import annotations

import json

from ..db import loads
from ..util import now_iso, today


def _outbox(ws, action: dict, content: str) -> str:
    d = ws.path("outbox")
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{today()}-action-{action['id']}-{action['kind']}.md"
    p.write_text(content, encoding="utf-8")
    return f"outbox:{p.relative_to(ws.root)}"


def _github(ws, repo: str | None):
    from ..sources.github import GitHubClient

    if not repo:
        return None
    gh = GitHubClient(repo)
    return gh if gh.can_write else None


def _approved_findings_md(db, scan_id: int, lang: str) -> str:
    from ..review.models import Finding
    from ..review.report import _finding_md, t

    rows = db.query("SELECT * FROM findings WHERE scan_id = ? AND status IN ('approved','published') ORDER BY id", (scan_id,))
    if not rows:
        return t(lang)["no_findings"]
    out = []
    for r in rows:
        f = Finding(skill=r["skill"], severity=r["severity"], category=r["category"], title=r["title"], body=r["body"] or "",
                    path=r["path"], line=r["line"], evidence=r["evidence"] or "", why=r["why"] or "",
                    suggestion=r["suggestion"] or "", confidence=r["confidence"] or 0, cwe=loads(r["meta"], {}).get("cwe"))
        out.append(_finding_md(f, t(lang), lang))
    return "\n\n".join(out)


def publish(ws, db, action_id: int) -> dict:
    a = db.one("SELECT * FROM actions WHERE id = ?", (action_id,))
    if not a or a["status"] != "approved":
        raise ValueError(f"aksi {action_id} belum approved")
    p = loads(a["payload"], {})
    kind = a["kind"]
    try:
        result = _execute(ws, db, a, p)
        status = "published"
    except Exception as e:
        result, status = f"gagal: {e}", "failed"
    db.update("actions", action_id, {"status": status, "result": result if isinstance(result, str) else json.dumps(result)})
    db.audit(a["approver"] or "?", f"action.{status}", f"action:{action_id}", {"kind": kind, "result": str(result)[:300]})
    if status == "published" and a["ref_type"] == "finding":
        db.update("findings", a["ref_id"], {"status": "published"})
    if status == "published" and a["ref_type"] == "question":
        db.update("questions", a["ref_id"], {"status": "sent"})
    return {"status": status, "result": result}


def _execute(ws, db, a: dict, p: dict):
    kind = a["kind"]
    lang = ws.get("comment_language", ws.get("language", "id"))
    if kind == "summary_comment":
        from ..review.report import t

        L = t(lang)
        body = p["body"]
        # replace the draft findings section with findings that are approved at publish time
        head = f"## {L['findings']}\n"
        if head in body:
            before, rest = body.split(head, 1)
            nxt = rest.find("\n## ")
            after = rest[nxt:] if nxt != -1 else ""
            body = before + head + "\n" + _approved_findings_md(db, a["scan_id"], lang) + "\n" + after
        gh = _github(ws, p.get("repo"))
        if gh:
            c = gh.upsert_sticky(int(p["pr"]), body)
            return c.get("html_url", "ok")
        return _outbox(ws, a, body)
    if kind == "inline_comment":
        gh = _github(ws, p.get("repo"))
        if gh:
            r = gh.create_review(int(p["pr"]), p["commit"], [{"path": p["path"], "line": int(p["line"]), "body": p["body"]}])
            return r.get("html_url", "ok")
        return _outbox(ws, a, f"{p['path']}:{p['line']}\n\n{p['body']}")
    if kind == "question":
        text = p["text"] + ("\n" + "\n".join(f"- [ ] {o}" for o in p.get("options") or []) if p.get("options") else "")
        if p.get("channel") == "slack":
            from ..knowledge.business import load_org
            from ..sources.slack import SlackClient

            sc = SlackClient()
            person = load_org(ws).person(p.get("recipient"))
            if sc.enabled and person and person.slack:
                sc.dm(person.slack, f"ReviewLoop: {text}")
                return f"slack:{person.slack}"
        gh = _github(ws, p.get("repo"))
        mention = f"@{p['recipient']} " if p.get("recipient") else ""
        body = f"<!-- reviewloop:question:{a['ref_id']} -->\n{mention}{text}"
        if gh and p.get("pr"):
            return gh.post_comment(int(p["pr"]), body).get("html_url", "ok")
        return _outbox(ws, a, body)
    if kind == "spec_archive":
        from ..knowledge import openspec, sidecar

        touched = openspec.archive_change(ws, p["change_id"])
        for cap, slug in touched:
            sidecar.verify_requirement(ws, cap, slug, a["approver"] or "?")
        return f"archived {p['change_id']}: {len(touched)} requirement"
    if kind == "spec_verify":
        from ..knowledge import sidecar

        for r in p.get("requirements", []):
            sidecar.verify_requirement(ws, r["capability"], r["slug"], a["approver"] or "?")
        return f"verified {len(p.get('requirements', []))} requirement"
    if kind == "glossary_verify":
        from ..knowledge.glossary import get_term, save_term

        t_ = get_term(ws, p["slug"])
        if not t_:
            raise ValueError("istilah tidak ada")
        t_.status, t_.last_reviewed, t_.owner = "verified", today(), t_.owner or (a["approver"] or "")
        save_term(ws, t_)
        return f"verified {p['slug']}"
    if kind == "glossary_publish":
        from ..knowledge.glossary import get_term, leak_check, save_term

        t_ = get_term(ws, p["slug"])
        if not t_ or t_.status != "verified":
            raise ValueError("hanya entri verified yang bisa dipublikasikan")
        issues = leak_check(t_, internal_names(ws, db))
        if issues:
            raise ValueError("leak check gagal: " + "; ".join(issues))
        t_.visibility = "public"
        save_term(ws, t_)
        return f"public {p['slug']}"
    if kind == "adopt_lesson":
        from ..learning.harness import adopt_lesson

        return json.dumps(adopt_lesson(ws, p["lesson_id"], a["approver"] or "?"))
    raise ValueError(f"jenis aksi tidak dikenal: {kind}")


def internal_names(ws, db) -> set[str]:
    names = {r.name for r in ws.repos()}
    names |= {r["name"] for r in db.query("SELECT name FROM repos")}
    # distinctive CamelCase type names (e.g. VoucherLedgerService) — plain words like "Server" are ignored
    for r in db.query("SELECT DISTINCT name FROM nodes WHERE kind IN ('class') AND length(name) >= 8 LIMIT 5000"):
        if sum(1 for ch in r["name"] if ch.isupper()) >= 2:
            names.add(r["name"])
    names |= set(ws.get("glossary.internal_names", []) or [])
    return names
