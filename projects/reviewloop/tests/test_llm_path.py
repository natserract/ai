"""The LLM path (non-offline): skill JSON parsing, critic drop, TL;DR and spec drafting through a scripted model."""
import json

from reviewloop.db import get_db
from reviewloop.graph.indexer import index_all
from reviewloop.knowledge import openspec
from reviewloop.llm.base import LLM, LLMResult
from reviewloop.review.engine import run_scan
from reviewloop.review.models import ScanTarget


class ScriptedLLM(LLM):
    name = "scripted"
    supports_tools = False

    def __init__(self, ws, db):
        super().__init__(ws, db)
        self.prompts = []

    def _complete(self, *, task, system, prompt, model, max_tokens, cache_prefix, hints):
        self.prompts.append((task, system, prompt, cache_prefix))
        if task == "skill:security-review":
            out = {"findings": [
                {"severity": "major", "category": "security/idor", "title": "bulk_import tanpa cek kepemilikan merchant",
                 "path": "app/vouchers.py", "line": 24, "evidence": "app/vouchers.py:24 @router.post(\"/api/vouchers/bulk\")",
                 "why": "Merchant lain bisa menimpa voucher", "suggestion": "Cek merchant_id user", "confidence": 0.8,
                 "cwe": "CWE-639"},
                {"severity": "minor", "category": "security/guess", "title": "Mungkin ada race condition",
                 "path": "app/vouchers.py", "line": 12, "evidence": "", "confidence": 0.4}]}
            return LLMResult(json.dumps(out), 100, 50)
        if task == "critic":
            return LLMResult(json.dumps({"verdicts": [{"idx": i, "keep": True, "confidence": 0.75, "reason": "didukung"}
                                                      for i, _ in enumerate(hints["findings"])]}), 50, 20)
        if task == "spec_change":
            return LLMResult(json.dumps({
                "proposal": "## Why\nDiskon tidak boleh melebihi cap merchant.\n\n## What Changes\n- merchant_cap",
                "design": "", "tasks": "- [ ] verifikasi",
                "deltas": [{"capability": "checkout", "added": [{"name": "Merchant cap", "text": "The system SHALL cap per merchant.",
                            "scenarios": [{"name": "cap", "when": ["diskon > cap"], "then": ["diskon = cap"]}]}]}]}), 80, 60)
        if task == "tldr":
            return LLMResult("Ringkasan dari model.", 10, 5)
        if task.startswith("skill:"):
            return LLMResult('{"findings": []}', 10, 2)
        if task == "questions":
            return LLMResult(json.dumps({"questions": [{"text": "Apakah merchant_cap wajib untuk semua merchant?",
                                                        "options": ["Ya", "Tidak"], "capability": "checkout",
                                                        "confidence": 0.3}]}), 20, 10)
        return LLMResult("{}", 1, 1)


def test_llm_findings_critic_specs(demo):
    demo.config["llm"]["provider"] = "scripted"
    db = get_db(demo.db_path)
    index_all(demo, db)
    llm = ScriptedLLM(demo, db)
    ctx = run_scan(demo, ScanTarget(kind="local", repo="payments", base="main", head="feature/voucher-cap"), llm=llm)
    titles = {f.title: f for f in ctx.findings}
    idor = titles["bulk_import tanpa cek kepemilikan merchant"]
    assert idor.status == "draft" and idor.confidence == 0.75 and idor.cwe == "CWE-639"
    assert titles["Mungkin ada race condition"].status == "dropped"        # no evidence → dropped
    assert ctx.tldr == "Ringkasan dari model."
    assert ctx.questions and ctx.questions[0].recipient == "dewi-gh"
    ch = openspec.read_change(demo, ctx.spec_change_id)
    assert ch.deltas[0].added[0].scenarios[0].when == ["diskon > cap"]
    # every call carries the untrusted-content rule and the cached L0 system map
    skill_calls = [p for p in llm.prompts if p[0].startswith("skill:")]
    assert all("<untrusted" in p[1] or "untrusted" in p[1] for p in skill_calls)
    assert all(p[3] and "Peta sistem" in p[3] for p in skill_calls)
    assert db.one("SELECT tokens_in FROM scans WHERE id = ?", (ctx.scan_id,))["tokens_in"] > 0
