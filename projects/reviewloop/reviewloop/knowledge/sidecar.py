"""Sidecar metadata for the learning loop: .reviewloop/meta/<capability>.yaml

Keeps OpenSpec files clean while tracking, per requirement: status (draft | verified | needs-review),
confidence, sources (provenance), who verified it and when, and the code it is tied to (for
staleness detection). Also stores verified business *facts* (e.g. answers to clarifying questions).
"""
from __future__ import annotations

from ..util import dump_yaml, load_yaml, sha, today, now_iso

STATUSES = ("draft", "verified", "needs-review")


def meta_path(ws, capability: str):
    return ws.path("meta", f"{capability}.yaml")


def load_meta(ws, capability: str) -> dict:
    data = load_yaml(meta_path(ws, capability), {}) or {}
    data.setdefault("capability", capability)
    data.setdefault("requirements", {})
    data.setdefault("facts", [])
    return data


def save_meta(ws, capability: str, data: dict) -> None:
    dump_yaml(meta_path(ws, capability), data)


def all_meta(ws) -> dict[str, dict]:
    d = ws.path("meta")
    if not d.exists():
        return {}
    return {p.stem: load_meta(ws, p.stem) for p in sorted(d.glob("*.yaml"))}


def set_requirement(ws, capability: str, slug: str, **fields) -> dict:
    data = load_meta(ws, capability)
    req = data["requirements"].setdefault(slug, {"status": "draft", "confidence": 0.5, "sources": []})
    for k, v in fields.items():
        if k == "sources":
            req["sources"] = sorted(set(req.get("sources", [])) | set(v or []))
        elif v is not None:
            req[k] = v
    save_meta(ws, capability, data)
    return req


def verify_requirement(ws, capability: str, slug: str, by: str) -> dict:
    return set_requirement(ws, capability, slug, status="verified", verified_by=by, last_verified=today(),
                           confidence=max(0.9, load_meta(ws, capability)["requirements"].get(slug, {}).get("confidence", 0.9)))


def code_hash(db, node_ids: list[str]) -> str | None:
    if not node_ids:
        return None
    rows = db.query(f"SELECT id, hash FROM nodes WHERE id IN ({','.join('?' * len(node_ids))})", node_ids)
    if not rows:
        return None
    return sha("|".join(f"{r['id']}={r['hash']}" for r in sorted(rows, key=lambda r: r["id"])))


def link_code(ws, db, capability: str, slug: str, node_ids: list[str]) -> None:
    set_requirement(ws, capability, slug, code_refs=sorted(set(node_ids)), code_hash=code_hash(db, node_ids))


def check_stale(ws, db) -> list[tuple[str, str]]:
    """Mark verified requirements whose underlying code changed as needs-review."""
    stale = []
    for cap, data in all_meta(ws).items():
        changed = False
        for slug, req in data["requirements"].items():
            refs = req.get("code_refs") or []
            if not refs or not req.get("code_hash"):
                continue
            cur = code_hash(db, refs)
            if cur != req["code_hash"] and req.get("status") == "verified":
                req["status"] = "needs-review"
                req["stale_since"] = today()
                stale.append((cap, slug))
                changed = True
        if changed:
            save_meta(ws, cap, data)
    return stale


def add_fact(ws, capability: str, text: str, *, source: str, verified_by: str | None, status: str = "verified") -> dict:
    data = load_meta(ws, capability)
    fact = {"text": text, "source": source, "status": status, "verified_by": verified_by, "at": now_iso()}
    data["facts"].append(fact)
    save_meta(ws, capability, data)
    return fact


def coverage(ws, capability_ids: list[str]) -> dict:
    total = len(capability_ids)
    covered = 0
    for cid in capability_ids:
        reqs = load_meta(ws, cid)["requirements"]
        if any(r.get("status") == "verified" for r in reqs.values()):
            covered += 1
    return {"covered": covered, "total": total, "ratio": round(covered / total, 2) if total else None}
