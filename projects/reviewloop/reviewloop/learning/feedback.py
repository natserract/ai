"""Reviewer feedback → false-positive memory, calibration and harness proposals."""
from __future__ import annotations

import re

from ..db import loads
from ..util import now_iso

REACTIONS = ("accepted", "approved", "edited", "dismissed")
DISMISS_WORDS = re.compile(r"false positive|bukan masalah|tidak relevan|salah|not an issue|wontfix|won't fix|intended|sengaja", re.I)
ACCEPT_WORDS = re.compile(r"\b(fixed|done|thanks|sudah|diperbaiki|good catch|nice catch|benar)\b", re.I)


def _dir_glob(path: str | None) -> str:
    if not path or "/" not in path:
        return "*"
    return path.rsplit("/", 1)[0] + "/*"


def record_feedback(db, finding_id: int, reaction: str, reason: str = "", actor: str = "") -> None:
    if reaction not in REACTIONS:
        raise ValueError(f"reaction harus salah satu dari {REACTIONS}")
    db.insert("feedback", {"finding_id": finding_id, "reaction": reaction, "reason": reason, "actor": actor, "ts": now_iso()})
    f = db.one("SELECT * FROM findings WHERE id = ?", (finding_id,))
    if not f:
        return
    if reaction == "dismissed":
        db.execute(
            "INSERT INTO fp_patterns (skill, category, path_glob, title_key, count, created_at, updated_at) VALUES (?,?,?,?,1,?,?) "
            "ON CONFLICT(skill, category, path_glob, title_key) DO UPDATE SET count = count + 1, updated_at = excluded.updated_at",
            (f["skill"], f["category"], _dir_glob(f["path"]), "", now_iso(), now_iso()))
        db.update("findings", finding_id, {"status": "dismissed"})
    elif reaction == "accepted":
        db.update("findings", finding_id, {"status": "accepted"})
    db.audit(actor or "?", f"feedback.{reaction}", f"finding:{finding_id}", reason)


def sync_github_feedback(ws, db, scan_id: int) -> dict:
    """Read reactions/replies on published inline comments and turn them into feedback."""
    from ..sources.github import GitHubClient

    scan = db.one("SELECT * FROM scans WHERE id = ?", (scan_id,))
    if not scan or "#" not in (scan["pr_key"] or ""):
        return {"synced": 0}
    repo, pr = scan["pr_key"].rsplit("#", 1)
    gh = GitHubClient(repo)
    comments = gh.review_comments(int(pr))
    by_finding: dict[int, dict] = {}
    for c in comments:
        m = re.search(r"reviewloop:finding:(\d+)", c.get("body") or "")
        if m:
            by_finding[int(m.group(1))] = c
    replies: dict[int, list[str]] = {}
    for c in comments:
        if c.get("in_reply_to_id"):
            replies.setdefault(c["in_reply_to_id"], []).append(c.get("body") or "")
    done = {r["finding_id"] for r in db.query("SELECT finding_id FROM feedback WHERE reaction IN ('accepted','dismissed')")}
    n = 0
    for fid, c in by_finding.items():
        if fid in done:
            continue
        reactions = gh.comment_reactions(c["id"])
        plus = sum(1 for r in reactions if r.get("content") in ("+1", "heart", "hooray"))
        minus = sum(1 for r in reactions if r.get("content") in ("-1", "confused"))
        texts = " ".join(replies.get(c["id"], []))
        if minus > plus or DISMISS_WORDS.search(texts):
            record_feedback(db, fid, "dismissed", texts[:300] or "reaksi 👎", "github")
            n += 1
        elif plus or ACCEPT_WORDS.search(texts):
            record_feedback(db, fid, "accepted", texts[:300] or "reaksi 👍", "github")
            n += 1
    return {"synced": n, "comments": len(by_finding)}


def answer_question(ws, db, question_id: int, answer: str, actor: str) -> dict:
    """An answer from a human becomes a *verified* fact on the capability (and is never asked again)."""
    from ..knowledge import sidecar

    q = db.one("SELECT * FROM questions WHERE id = ?", (question_id,))
    if not q:
        raise ValueError(f"pertanyaan {question_id} tidak ada")
    db.update("questions", question_id, {"answer": answer, "status": "answered", "answered_at": now_iso()})
    fact = None
    cap = q["capability"] or "general"
    scan = db.one("SELECT pr_key FROM scans WHERE id = ?", (q["scan_id"],))
    fact = sidecar.add_fact(ws, cap, f"T: {q['text']} — J: {answer}", source=f"question#{question_id} ({(scan or {}).get('pr_key')})",
                            verified_by=actor)
    db.audit(actor, "question.answered", f"question:{question_id}", answer[:300])
    return {"question": question_id, "fact": fact, "capability": cap, "meta": loads(q["meta"], {})}
