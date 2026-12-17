"""Clarifying questions: generated when assumptions are weak, routed via the org model, never repeated."""
from __future__ import annotations

from ..knowledge.business import load_org
from .models import Question

Q_SYSTEM = ("Susun maksimal {n} clarifying question untuk author PR, HANYA untuk asumsi bisnis/perilaku yang tidak "
            "bisa dipastikan dari konteks (spec, dokumen, diskusi). Pertanyaan harus spesifik dan sebisa mungkin tertutup "
            "dengan pilihan jawaban. Bahasa: {lang}. Balas JSON: {{\"questions\": [{{\"text\": \"...\", \"options\": [\"...\"], "
            "\"capability\": \"id atau null\", \"reason\": \"asumsi apa yang lemah\", \"confidence\": 0-1}}]}}. "
            "Jika tidak ada yang perlu ditanyakan, kembalikan {{\"questions\": []}}.")


def llm_questions(ctx) -> list[Question]:
    n = int(ctx.ws.get("thresholds.max_questions", 3))
    data, _ = ctx.llm.complete_json("questions", Q_SYSTEM.format(n=n, lang=ctx.lang),
                                    ctx.bundle.text(("diff", "spec", "discussion", "business")),
                                    cache_prefix=ctx.bundle.cache_prefix, hints={})
    out = []
    for q in (data or {}).get("questions", []) if isinstance(data, dict) else []:
        if isinstance(q, dict) and q.get("text"):
            out.append(Question(text=q["text"], options=[str(o) for o in q.get("options") or []],
                                capability=q.get("capability"), reason=q.get("reason", ""),
                                confidence=float(q.get("confidence") or 0.5)))
    return out


def finalize(ctx, questions: list[Question]) -> list[Question]:
    org = load_org(ctx.ws)
    senior_roles = ctx.ws.get("approval.senior_roles", [])
    max_q = int(ctx.ws.get("thresholds.max_questions", 3))
    answered = {r["fingerprint"] for r in ctx.db.query("SELECT fingerprint FROM questions WHERE status = 'answered'")}
    pending_same_pr = {r["fingerprint"] for r in ctx.db.query(
        "SELECT q.fingerprint FROM questions q JOIN scans s ON s.id = q.scan_id WHERE s.pr_key = ? AND q.status IN ('pending','sent')",
        (ctx.target.key,))}
    author = ctx.meta.get("author")
    author_p = org.person(author)
    out, seen = [], set()
    for q in sorted(questions, key=lambda q: q.confidence):
        fp = q.fingerprint
        if fp in answered or fp in pending_same_pr or fp in seen:
            continue
        seen.add(fp)
        recipient = author_p or (org.accountable(q.capability) if q.capability else None)
        if recipient:
            q.recipient = recipient.github or recipient.handle
            q.role = recipient.role
            q.channel = "slack" if (recipient.slack and not author) else "github"
        else:
            q.recipient = author or None
            q.channel = "github"
        q.strict_approval = org.is_senior(recipient, senior_roles) or bool(
            recipient and author_p and recipient.team and author_p.team and recipient.team != author_p.team)
        out.append(q)
        if len(out) >= max_q:
            break
    return out
