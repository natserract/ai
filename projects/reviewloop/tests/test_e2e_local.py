"""End-to-end on the two-repo demo, offline provider."""
from reviewloop.approval import queue as AQ
from reviewloop.db import get_db
from reviewloop.graph.indexer import index_all
from reviewloop.knowledge import glossary as GL
from reviewloop.knowledge import openspec, sidecar
from reviewloop.learning.feedback import answer_question, record_feedback
from reviewloop.learning.metrics import compute
from reviewloop.review.engine import run_scan
from reviewloop.review.models import ScanTarget


def _scan(ws):
    index_all(ws, get_db(ws.db_path))
    return run_scan(ws, ScanTarget(kind="local", repo="payments", base="main", head="feature/voucher-cap"))


def test_scan_finds_cross_repo_impact_and_risks(demo):
    ctx = _scan(demo)
    cats = {f.category for f in ctx.findings}
    assert {"contract/removed-symbol", "contract/cross-repo-consumers", "security/sql-injection",
            "security/sensitive-logging", "db/destructive-migration", "db/not-null-without-default",
            "supply-chain/typosquatting", "tests/missing"} <= cats
    # cross-repo: the TypeScript client in checkout-web consumes the changed endpoint
    cross = ctx.impact.cross_repo_consumers()
    assert any(a.repo == "checkout-web" and a.name == "fetchVoucher" for a in cross)
    assert [r["qualname"] for r in ctx.impact.removed_symbols] == ["legacy_discount"]
    assert ctx.risk == "high"
    assert "checkout" in ctx.capabilities
    report = (demo.path("reports") / "LOCAL-featurevoucher-cap.md").read_text()
    assert "```mermaid" in report and "Istilah di PR ini" in report and "Checklist reviewer" in report
    assert "## [" not in report          # glossary links never inside headings
    assert ctx.spec_change_id and openspec.read_change(demo, ctx.spec_change_id)


def test_offline_spec_draft_without_requirements_is_not_archivable(demo):
    ctx = _scan(demo)
    assert ctx.spec_change_id                      # proposal written for the reviewer
    assert not [a for a in AQ.pending(get_db(demo.db_path)) if a["kind"] == "spec_archive"]


def test_spec_archive_requires_approval_and_verifies(demo):
    from tests.test_llm_path import ScriptedLLM

    db = get_db(demo.db_path)
    index_all(demo, db)
    ctx = run_scan(demo, ScanTarget(kind="local", repo="payments", base="main", head="feature/voucher-cap"),
                   llm=ScriptedLLM(demo, db))
    actions = [a for a in AQ.pending(db) if a["kind"] == "spec_archive"]
    assert actions and actions[0]["tier"] == "strict"
    assert not AQ.can_auto(demo, db, db.one("SELECT * FROM actions WHERE id = ?", (actions[0]["id"],)))
    assert sidecar.load_meta(demo, "checkout")["requirements"]["merchant-cap"]["status"] == "draft"
    AQ.approve(demo, db, actions[0]["id"], "lead")
    assert openspec.read_change(demo, ctx.spec_change_id).archived
    assert openspec.read_spec(demo, "checkout").requirement("Merchant cap")
    meta = sidecar.load_meta(demo, "checkout")["requirements"]["merchant-cap"]
    assert meta["status"] == "verified" and meta["verified_by"] == "lead" and meta["code_refs"]
    assert db.one("SELECT COUNT(*) c FROM audit_log WHERE action = 'action.published'")["c"] >= 1


def test_feedback_suppresses_repeated_false_positive(demo):
    ctx = _scan(demo)
    db = get_db(demo.db_path)
    f = next(x for x in ctx.findings if x.category == "tests/missing")
    record_feedback(db, f.id, "dismissed", "repo ini memakai test integrasi terpisah", "lead")
    ctx2 = _scan(demo)
    f2 = next(x for x in ctx2.findings if x.category == "tests/missing")
    assert f2.status == "draft"           # one dismissal is not enough
    record_feedback(db, f2.id, "dismissed", "sama", "lead")
    ctx3 = _scan(demo)
    f3 = next(x for x in ctx3.findings if x.category == "tests/missing")
    assert f3.status == "suppressed" and "fp_pattern" in f3.meta["suppressed_by"]


def test_answer_becomes_verified_fact_and_is_not_asked_again(demo):
    demo.config["thresholds"]["business_confidence"] = 0.99   # force a clarifying question
    ctx = _scan(demo)
    assert ctx.questions, "expected a clarifying question"
    q = ctx.questions[0]
    assert q.recipient == "dewi-gh"       # routed to the PR author via org.yaml
    res = answer_question(demo, get_db(demo.db_path), q.id, "Aturan baru: cap per merchant", "dewi")
    facts = sidecar.load_meta(demo, res["capability"])["facts"]
    assert facts and facts[-1]["status"] == "verified"
    ctx2 = _scan(demo)
    assert all(x.fingerprint != q.fingerprint for x in ctx2.questions)


def test_glossary_personalisation(demo):
    ctx = _scan(demo)
    shown = [t.slug for t in ctx.report_terms]
    assert "sql-injection" in shown
    GL.mark_understood(get_db(demo.db_path), "tester", "sql-injection")
    ctx2 = _scan(demo)
    assert "sql-injection" not in [t.slug for t in ctx2.report_terms]


def test_metrics_and_no_unapproved_actions(demo):
    _scan(demo)
    m = compute(demo, get_db(demo.db_path))
    assert m["scans"] == 1 and m["actions_without_approval"] == 0
