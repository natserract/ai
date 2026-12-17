"""Replay set: historical PRs with known outcomes, used to measure recall/precision/retrieval and to
probe harness edits.

.reviewloop/replay/<case>.yaml
  id: voucher-race
  repo: payments           # optional; default first repo
  base: <sha|ref>          # local mode   (or)   patch: replay/patches/x.diff
  head: <sha|ref>
  title: "..."             # optional
  split: train | heldout
  expected:                # what a good review must catch
    - {category: "security/sql-injection", path: "app/vouchers.py"}
  forbidden:               # known false positives
    - {category: "tests/missing"}
  relevant_files: ["app/vouchers.py", "checkout-web:src/api.ts"]
"""
from __future__ import annotations

from pathlib import Path

from ..db import get_db
from ..util import load_yaml, now_iso


def load_cases(ws, split: str | None = None) -> list[dict]:
    d = ws.path("replay")
    out = []
    if not d.exists():
        return out
    for p in sorted(d.glob("*.y*ml")):
        c = load_yaml(p, {}) or {}
        c.setdefault("id", p.stem)
        c.setdefault("split", "train")
        if split is None or c["split"] == split:
            out.append(c)
    return out


def _match(f: dict, exp: dict) -> bool:
    if exp.get("category") and not (f["category"] or "").startswith(exp["category"]):
        return False
    if exp.get("path") and (f["path"] or "") != exp["path"]:
        return False
    if exp.get("keyword") and exp["keyword"].lower() not in f"{f['title']} {f['body']} {f['evidence']}".lower():
        return False
    return True


def run_case(ws, case: dict, harness: dict | None = None, llm=None) -> dict:
    from ..review.engine import run_scan
    from ..review.models import ScanTarget

    repo = case.get("repo")
    if case.get("patch"):
        patch = case["patch"]
        patch_path = str((ws.rl_dir / patch) if not Path(patch).is_absolute() else Path(patch))
        target = ScanTarget(kind="patch", repo=repo, patch_path=patch_path, title=case.get("title"))
    else:
        target = ScanTarget(kind="local", repo=repo, base=case["base"], head=case["head"], title=case.get("title"))
    ctx = run_scan(ws, target, publish_auto=False, enqueue=False, write_report=False, generate_specs=False,
                   generate_glossary=False, harness=harness, llm=llm, reviewer="replay", status_label="replay")
    db = ctx.db
    findings = db.query("SELECT * FROM findings WHERE scan_id = ? AND status = 'draft' AND visibility = 'publish'",
                        (ctx.scan_id,))
    expected = case.get("expected") or []
    forbidden = case.get("forbidden") or []
    hit_exp = [e for e in expected if any(_match(f, e) for f in findings)]
    tp = [f for f in findings if any(_match(f, e) for e in expected)]
    # strict precision: every published finding that does not match an expected one counts against precision
    fp = [f for f in findings if f not in tp]
    ctx_items = {r["item"] for r in db.query("SELECT item FROM scan_context WHERE scan_id = ?", (ctx.scan_id,))}
    rel = case.get("relevant_files") or []

    def found(path: str) -> bool:
        p = path.split(":", 1)[-1]
        return any(i == p or i.endswith("/" + p) or p in i for i in ctx_items)

    rel_hit = [r for r in rel if found(r)]
    by_cat: dict[str, list[int]] = {}
    for e in expected:
        cat = (e.get("category") or "?").split("/")[0]
        by_cat.setdefault(cat, [0, 0])
        by_cat[cat][1] += 1
        if e in hit_exp:
            by_cat[cat][0] += 1
    return {
        "case": case["id"], "scan_id": ctx.scan_id, "expected": len(expected), "hit": len(hit_exp),
        "tp": len(tp), "fp": len(fp), "forbidden_hits": sum(1 for f in findings if any(_match(f, e) for e in forbidden)),
        "relevant": len(rel), "relevant_hit": len(rel_hit), "by_cat": by_cat,
        "misses": [{"case": case["id"], **e} for e in expected if e not in hit_exp],
    }


def aggregate(results: list[dict]) -> dict:
    exp = sum(r["expected"] for r in results)
    hit = sum(r["hit"] for r in results)
    tp = sum(r["tp"] for r in results)
    fp = sum(r["fp"] for r in results)
    rel = sum(r["relevant"] for r in results)
    rel_hit = sum(r["relevant_hit"] for r in results)
    cats: dict[str, list[int]] = {}
    for r in results:
        for c, (h, n) in r["by_cat"].items():
            cats.setdefault(c, [0, 0])
            cats[c][0] += h
            cats[c][1] += n
    return {
        "cases": len(results), "recall": round(hit / exp, 3) if exp else None,
        "precision": round(tp / (tp + fp), 3) if (tp + fp) else None,
        "retrieval_recall": round(rel_hit / rel, 3) if rel else None,
        "recall_by_category": {c: round(h / n, 3) for c, (h, n) in cats.items() if n},
        "forbidden_hits": sum(r["forbidden_hits"] for r in results),
        "misses": [m for r in results for m in r["misses"]], "per_case": results,
    }


def run_replay(ws, split: str | None = None, harness: dict | None = None, label: str = "replay", llm=None,
               record: bool = True) -> dict:
    cases = load_cases(ws, split)
    results = []
    for c in cases:
        try:
            results.append(run_case(ws, c, harness=harness, llm=llm))
        except Exception as e:
            results.append({"case": c["id"], "error": str(e), "expected": len(c.get("expected") or []), "hit": 0,
                            "tp": 0, "fp": 0, "forbidden_hits": 0, "relevant": len(c.get("relevant_files") or []),
                            "relevant_hit": 0, "by_cat": {}, "misses": []})
    agg = aggregate(results)
    if record:
        db = get_db(ws.db_path)
        db.insert("harness_runs", {"kind": "replay", "label": label, "split": split or "all",
                                   "metrics": {k: v for k, v in agg.items() if k != "per_case"}, "ts": now_iso()})
    return agg
