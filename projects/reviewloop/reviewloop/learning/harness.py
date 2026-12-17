"""The review *harness* as an editable artifact + Propose–Probe–Compose (inspired by Harness², Google Research).

.reviewloop/harness.yaml
  global_rules: ["..."]                         # appended to the cached prompt prefix
  skills: {<skill>: {rules: [...], min_confidence: 0.6, disabled: false}}
  suppress: [{skill, category, path_glob, reason}]
  budget: {slots: {diff: .35, ...}}
  thresholds: {finding_min_confidence: .5}

Loop
  propose  — candidate edits from reviewer feedback (dismissed findings, FP patterns) and replay misses
  probe    — run the replay *train* split with baseline vs. each candidate
  compose  — keep edits that raise F1 without lowering any category's recall; confirm on *heldout*
  adopt    — a Lesson is written as `proposed` and enqueued as a strict approval action; only an
             approved lesson changes harness.yaml
"""
from __future__ import annotations

import copy
import json
from collections import Counter

from ..knowledge.lessons import Lesson, save_lesson
from ..util import dump_yaml, load_yaml, today, slugify

EMPTY = {"version": 1, "global_rules": [], "skills": {}, "suppress": [], "budget": {}, "thresholds": {}}


def load_harness(ws) -> dict:
    data = load_yaml(ws.path("harness.yaml"), None)
    h = copy.deepcopy(EMPTY)
    if isinstance(data, dict):
        h.update(data)
    return h


def save_harness(ws, h: dict) -> None:
    dump_yaml(ws.path("harness.yaml"), h)


def apply_edit(h: dict, edit: dict) -> dict:
    h = copy.deepcopy(h)
    op = edit.get("op")
    if op == "add_rule":
        rules = h.setdefault("skills", {}).setdefault(edit["skill"], {}).setdefault("rules", [])
        if edit["text"] not in rules:
            rules.append(edit["text"])
    elif op == "add_global_rule":
        if edit["text"] not in h.setdefault("global_rules", []):
            h["global_rules"].append(edit["text"])
    elif op == "suppress":
        rule = {k: edit[k] for k in ("skill", "category", "path_glob", "reason") if k in edit}
        if rule not in h.setdefault("suppress", []):
            h["suppress"].append(rule)
    elif op == "set_min_confidence":
        h.setdefault("skills", {}).setdefault(edit["skill"], {})["min_confidence"] = float(edit["value"])
    elif op == "disable_skill":
        h.setdefault("skills", {}).setdefault(edit["skill"], {})["disabled"] = True
    elif op == "set_budget_slot":
        slots = h.setdefault("budget", {}).setdefault("slots", {})
        slots[edit["slot"]] = float(edit["value"])
    else:
        raise ValueError(f"operasi harness tidak dikenal: {op}")
    return h


def describe_edit(edit: dict) -> str:
    op = edit.get("op")
    if op == "add_rule":
        return f"tambah aturan ke skill {edit['skill']}: {edit['text']}"
    if op == "add_global_rule":
        return f"tambah aturan global: {edit['text']}"
    if op == "suppress":
        return f"sembunyikan {edit.get('category')} ({edit.get('skill')}) di {edit.get('path_glob')}: {edit.get('reason', '')}"
    if op == "set_min_confidence":
        return f"min confidence skill {edit['skill']} = {edit['value']}"
    if op == "disable_skill":
        return f"nonaktifkan skill {edit['skill']}"
    if op == "set_budget_slot":
        return f"budget slot {edit['slot']} = {edit['value']}"
    return json.dumps(edit, ensure_ascii=False)


# ---------------------------------------------------------------------------
# propose
# ---------------------------------------------------------------------------

def propose(ws, db, llm=None, last_replay: dict | None = None) -> list[dict]:
    edits: list[dict] = []
    after = int(ws.get("thresholds.fp_suppress_after", 2))
    for p in db.query("SELECT * FROM fp_patterns WHERE count >= ? ORDER BY count DESC LIMIT 20", (max(1, after - 1),)):
        edits.append({"op": "suppress", "skill": p["skill"], "category": p["category"], "path_glob": p["path_glob"],
                      "reason": f"di-dismiss {p['count']}x oleh reviewer", "evidence": f"fp_patterns#{p['id']}"})
    # skills with many low-confidence dismissals → raise min_confidence
    rows = db.query("SELECT f.skill, f.confidence, fb.reaction FROM feedback fb JOIN findings f ON f.id = fb.finding_id")
    by_skill: dict[str, list] = {}
    for r in rows:
        by_skill.setdefault(r["skill"], []).append(r)
    for skill, rs in by_skill.items():
        dismissed = [r["confidence"] for r in rs if r["reaction"] == "dismissed"]
        accepted = [r["confidence"] for r in rs if r["reaction"] in ("accepted", "approved", "edited")]
        if len(dismissed) >= 3 and accepted:
            cut = round(min(0.9, sorted(dismissed)[len(dismissed) // 2] + 0.05), 2)
            if cut < min(accepted):
                edits.append({"op": "set_min_confidence", "skill": skill, "value": cut,
                              "evidence": f"{len(dismissed)} dismissed, accepted min {min(accepted):.2f}"})
    # replay misses → add a focus rule to the skill responsible for that category
    if last_replay:
        for miss in last_replay.get("misses", [])[:10]:
            cat = miss.get("category", "")
            skill = {"security": "security-review", "db": "db-migration-review", "contract": "api-contract-review",
                     "tests": "test-coverage", "performance": "performance"}.get(cat.split("/")[0], "impact-analysis")
            edits.append({"op": "add_rule", "skill": skill,
                          "text": f"Periksa secara khusus pola '{cat}' pada {miss.get('path') or 'file yang berubah'}.",
                          "evidence": f"replay miss {miss.get('case')}"})
    # LLM proposals from dismissal reasons
    if llm is not None:
        reasons = [r["reason"] for r in db.query("SELECT reason FROM feedback WHERE reaction = 'dismissed' AND reason != '' "
                                                 "ORDER BY id DESC LIMIT 40")]
        if reasons:
            system = ("Kamu mengusulkan edit kecil pada harness review berdasarkan alasan reviewer menolak temuan. "
                      "Operasi yang tersedia: add_rule{skill,text}, add_global_rule{text}, suppress{skill,category,path_glob,reason}. "
                      "Balas JSON {\"edits\": [...]} maksimal 5 edit, masing-masing dengan field evidence.")
            data, _ = llm.complete_json("harness_propose", system, "\n".join(f"- {r}" for r in reasons), fast=True,
                                        hints={"reasons": reasons})
            for e in (data or {}).get("edits", []) if isinstance(data, dict) else []:
                if isinstance(e, dict) and e.get("op") in ("add_rule", "add_global_rule", "suppress"):
                    edits.append(e)
    uniq, seen = [], set()
    for e in edits:
        key = json.dumps({k: v for k, v in e.items() if k != "evidence"}, sort_keys=True)
        if key not in seen:
            seen.add(key)
            uniq.append(e)
    return uniq


# ---------------------------------------------------------------------------
# probe + compose
# ---------------------------------------------------------------------------

def f1(m: dict) -> float:
    p, r = m.get("precision") or 0, m.get("recall") or 0
    return round(2 * p * r / (p + r), 3) if (p + r) else 0.0


def _no_category_regression(base: dict, cand: dict) -> bool:
    for cat, r in (base.get("recall_by_category") or {}).items():
        if (cand.get("recall_by_category") or {}).get(cat, 0) + 1e-9 < r:
            return False
    return True


def probe_and_compose(ws, edits: list[dict], *, run_replay, llm=None) -> dict:
    """run_replay(harness, split) -> metrics dict. Returns a summary and writes a proposed Lesson."""
    base_h = load_harness(ws)
    baseline = run_replay(base_h, "train")
    results = []
    kept = []
    for e in edits:
        try:
            cand_h = apply_edit(base_h, e)
        except (KeyError, ValueError):
            continue
        m = run_replay(cand_h, "train")
        ok = f1(m) > f1(baseline) or (f1(m) == f1(baseline) and (m.get("precision") or 0) > (baseline.get("precision") or 0))
        ok = ok and _no_category_regression(baseline, m)
        results.append({"edit": e, "metrics": m, "f1": f1(m), "kept": ok})
        if ok:
            kept.append(e)
    summary = {"baseline": baseline, "baseline_f1": f1(baseline), "candidates": results, "kept": kept}
    if not kept:
        summary["lesson"] = None
        return summary
    composed = base_h
    for e in kept:
        composed = apply_edit(composed, e)
    train_after = run_replay(composed, "train")
    held_base = run_replay(base_h, "heldout")
    held_new = run_replay(composed, "heldout")
    summary["composed_train"] = train_after
    summary["heldout"] = {"before": held_base, "after": held_new}
    if f1(held_new) + 1e-9 < f1(held_base):
        summary["lesson"] = None
        summary["rejected_reason"] = "F1 heldout turun — kemungkinan overfit pada train"
        return summary
    title = "; ".join(describe_edit(e) for e in kept)[:120]
    lesson = Lesson(id=f"{today()}-{slugify(title, 40)}", title=title, status="proposed", edits=kept,
                    evidence=[e.get("evidence", "") for e in kept if e.get("evidence")],
                    metrics_before={"train_f1": f1(baseline), "heldout_f1": f1(held_base)},
                    metrics_after={"train_f1": f1(train_after), "heldout_f1": f1(held_new)},
                    body="\n".join(f"- {describe_edit(e)}" for e in kept))
    save_lesson(ws, lesson)
    summary["lesson"] = lesson.id
    return summary


def adopt_lesson(ws, lesson_id: str, approver: str) -> dict:
    from ..knowledge.lessons import get_lesson

    lesson = get_lesson(ws, lesson_id)
    if not lesson:
        raise ValueError(f"lesson {lesson_id} tidak ada")
    h = load_harness(ws)
    for e in lesson.edits:
        h = apply_edit(h, e)
    save_harness(ws, h)
    lesson.status = "adopted"
    lesson.approver = approver
    save_lesson(ws, lesson)
    return {"adopted": lesson_id, "edits": len(lesson.edits)}


def feedback_summary(db) -> dict:
    c = Counter(r["reaction"] for r in db.query("SELECT reaction FROM feedback"))
    return dict(c)
