"""Metrics from the RFC, computed from the local database."""
from __future__ import annotations

import statistics

from ..db import loads
from ..knowledge import glossary as GL
from ..knowledge import sidecar
from ..knowledge.business import load_business


def compute(ws, db) -> dict:
    real = "status NOT IN ('replay','failed','running')"
    scans = db.query(f"SELECT * FROM scans WHERE {real}")
    fb = db.query("SELECT reaction FROM feedback")
    good = sum(1 for r in fb if r["reaction"] in ("accepted", "approved", "edited"))
    dismissed = sum(1 for r in fb if r["reaction"] == "dismissed")
    n = good + dismissed
    qs = db.query("SELECT status FROM questions")
    sent = sum(1 for q in qs if q["status"] in ("sent", "answered"))
    answered = sum(1 for q in qs if q["status"] == "answered")
    actions = db.query("SELECT status, approver FROM actions WHERE status = 'published'")
    unapproved = sum(1 for a in actions if not a["approver"])
    durations = [s["duration_s"] for s in scans if s["duration_s"]]
    costs = [s["cost_usd"] for s in scans if s["cost_usd"] is not None]
    tokens = [(s["tokens_in"] or 0) + (s["tokens_out"] or 0) for s in scans]
    critical = [c.id for c in load_business(ws).capabilities if c.critical]
    terms = GL.load_terms(ws)
    term_hits = 0
    term_total = 0
    for s in scans[-50:]:
        meta = loads(s["meta"], {})
        term_total += 1 if meta.get("terms") is not None else 0
        term_hits += 1 if meta.get("terms") else 0
    reachable_missed = db.one(
        "SELECT COUNT(*) c FROM findings WHERE category = 'security/vulnerable-dependency' AND status = 'dismissed'")["c"]
    last_replay = db.one("SELECT metrics, ts FROM harness_runs WHERE kind = 'replay' ORDER BY id DESC LIMIT 1")
    understood = db.query("SELECT reviewer, COUNT(*) c FROM term_progress WHERE understood = 1 GROUP BY reviewer")
    return {
        "scans": len(scans),
        "acceptance_rate": round(good / n, 2) if n else None,
        "false_positive_rate": round(dismissed / n, 2) if n else None,
        "feedback_samples": n,
        "question_answer_rate": round(answered / sent, 2) if sent else None,
        "actions_without_approval": unapproved,
        "latency_p50_s": round(statistics.median(durations), 1) if durations else None,
        "cost_per_pr_usd": round(sum(costs) / len(costs), 4) if costs else None,
        "tokens_per_pr": int(sum(tokens) / len(tokens)) if tokens else None,
        "spec_coverage_critical": sidecar.coverage(ws, critical),
        "glossary": {"total": len(terms), "verified": sum(1 for t in terms if t.status == "verified"),
                     "public": sum(1 for t in terms if t.visibility == "public" and t.status == "verified"),
                     "reports_with_terms": f"{term_hits}/{term_total}"},
        "terms_understood_by_reviewer": {r["reviewer"]: r["c"] for r in understood},
        "dismissed_cve_findings": reachable_missed,
        "replay": loads(last_replay["metrics"], {}) if last_replay else None,
        "replay_at": last_replay["ts"] if last_replay else None,
    }
