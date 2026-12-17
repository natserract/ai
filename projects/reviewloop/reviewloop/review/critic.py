"""Accuracy gates: evidence required, false-positive memory, per-category calibration, LLM critic pass."""
from __future__ import annotations

import json

from ..util import glob_match
from .models import Finding, SEV_RANK


def evidence_gate(findings: list[Finding]) -> list[Finding]:
    for f in findings:
        if not (f.evidence or "").strip():
            f.status = "dropped"
            f.meta["dropped_reason"] = "tanpa bukti"
    return findings


def _dir_glob(path: str | None) -> str:
    if not path or "/" not in path:
        return "*"
    return path.rsplit("/", 1)[0] + "/*"


def fp_memory(ctx, findings: list[Finding]) -> list[Finding]:
    """Suppress findings that reviewers dismissed repeatedly (same skill + category + directory)."""
    after = int(ctx.ws.get("thresholds.fp_suppress_after", 2))
    patterns = ctx.db.query("SELECT * FROM fp_patterns WHERE count >= ?", (after,))
    rules = list(ctx.harness.get("suppress") or [])
    for f in findings:
        if f.status != "draft":
            continue
        for p in patterns:
            if p["skill"] == f.skill and p["category"] == f.category and glob_match(f.path or "", [p["path_glob"]]):
                f.status = "suppressed"
                f.meta["suppressed_by"] = f"fp_pattern#{p['id']} (di-dismiss {p['count']}x)"
                break
        for r in rules:
            if f.status != "draft":
                break
            if (not r.get("skill") or r["skill"] == f.skill) and (not r.get("category") or r["category"] == f.category) \
                    and glob_match(f.path or "", [r.get("path_glob", "*")]):
                f.status = "suppressed"
                f.meta["suppressed_by"] = f"harness rule: {r.get('reason', '')}"
    return findings


def category_precision(db) -> dict[str, dict]:
    rows = db.query("SELECT f.category, fb.reaction FROM feedback fb JOIN findings f ON f.id = fb.finding_id")
    stats: dict[str, dict] = {}
    for r in rows:
        s = stats.setdefault(r["category"], {"accepted": 0, "dismissed": 0})
        if r["reaction"] in ("accepted", "edited"):
            s["accepted"] += 1
        elif r["reaction"] == "dismissed":
            s["dismissed"] += 1
    for s in stats.values():
        n = s["accepted"] + s["dismissed"]
        s["n"] = n
        s["precision"] = round(s["accepted"] / n, 2) if n else None
    return stats


def calibrate(ctx, findings: list[Finding]) -> list[Finding]:
    low = float(ctx.ws.get("thresholds.low_precision_category", 0.3))
    min_n = int(ctx.ws.get("thresholds.low_precision_min_samples", 5))
    stats = category_precision(ctx.db)
    min_conf = float(((ctx.harness.get("thresholds") or {}).get("finding_min_confidence"))
                     or ctx.ws.get("thresholds.finding_min_confidence", 0.5))
    for f in findings:
        s = stats.get(f.category)
        if s and s["n"] >= min_n and s["precision"] is not None and s["precision"] < low:
            f.visibility = "dashboard_only"
            f.meta["calibration"] = f"precision kategori {s['precision']} (n={s['n']})"
        skill_cfg = (ctx.harness.get("skills") or {}).get(f.skill) or {}
        threshold = float(skill_cfg.get("min_confidence", min_conf))
        if f.confidence < threshold and f.severity not in ("blocker",):
            f.visibility = "dashboard_only"
            f.meta.setdefault("calibration", f"confidence {f.confidence} < {threshold}")
    return findings


CRITIC_SYSTEM = ("Kamu adalah critic yang skeptis. Untuk setiap temuan, coba BANTAH dengan membaca konteks. "
                 "Pertahankan (keep=true) hanya jika bukti di konteks benar-benar mendukung. "
                 "Balas JSON: {\"verdicts\": [{\"idx\": n, \"keep\": bool, \"confidence\": 0-1, \"reason\": \"...\"}]}")


def llm_critic(ctx, findings: list[Finding]) -> list[Finding]:
    pending = [f for f in findings if f.status == "draft" and f.meta.get("llm")]
    if not pending:
        return findings
    payload = [{"idx": i, "severity": f.severity, "title": f.title, "path": f.path, "line": f.line,
                "evidence": f.evidence, "why": f.why} for i, f in enumerate(pending)]
    prompt = f"{ctx.bundle.text(('diff', 'graph', 'spec'))}\n\n## TEMUAN UNTUK DIVERIFIKASI\n{json.dumps(payload, ensure_ascii=False)}"
    data, _ = ctx.llm.complete_json("critic", CRITIC_SYSTEM, prompt, critic=True, cache_prefix=ctx.bundle.cache_prefix,
                                    hints={"findings": payload})
    verdicts = {v.get("idx"): v for v in (data or {}).get("verdicts", []) if isinstance(v, dict)}
    for i, f in enumerate(pending):
        v = verdicts.get(i)
        if v is None:
            continue
        f.meta["critic"] = v.get("reason", "")
        if not v.get("keep", True):
            f.status = "dropped"
            f.meta["dropped_reason"] = "critic: " + v.get("reason", "")
        elif v.get("confidence") is not None:
            try:
                f.confidence = round(min(f.confidence, float(v["confidence"])), 2)
            except (TypeError, ValueError):
                pass
    return findings


def cap_findings(ctx, findings: list[Finding]) -> list[Finding]:
    limit = int(ctx.ws.get("thresholds.max_findings", 15))
    live = [f for f in findings if f.status == "draft" and f.visibility == "publish"]
    live.sort(key=lambda f: (SEV_RANK.get(f.severity, 9), -f.confidence))
    for f in live[limit:]:
        f.visibility = "dashboard_only"
        f.meta.setdefault("calibration", "melebihi batas jumlah temuan per PR")
    return findings


def run_gates(ctx, findings: list[Finding]) -> list[Finding]:
    findings = evidence_gate(findings)
    findings = fp_memory(ctx, findings)
    findings = llm_critic(ctx, findings)
    findings = calibrate(ctx, findings)
    return cap_findings(ctx, findings)
