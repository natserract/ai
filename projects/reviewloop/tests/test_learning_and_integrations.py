import hashlib
import hmac
import json
import sys
import textwrap
from types import SimpleNamespace

from fastapi.testclient import TestClient

from reviewloop.approval import queue as AQ
from reviewloop.dashboard.app import create_app
from reviewloop.db import get_db
from reviewloop.graph.indexer import index_all
from reviewloop.knowledge import glossary as GL
from reviewloop.learning import harness as H
from reviewloop.learning.feedback import record_feedback
from reviewloop.learning.replay import run_replay
from reviewloop.llm.base import Tool
from reviewloop.publicsite.build import build_site
from reviewloop.review.engine import run_scan
from reviewloop.review.models import ScanTarget
from tests.conftest import git


# ---------------------------------------------------------------------------
# Claude provider: tool-use agent loop (fake SDK client, no network)
# ---------------------------------------------------------------------------

class _Block(SimpleNamespace):
    def model_dump(self):
        return dict(self.__dict__)


def test_anthropic_agent_loop_runs_tools(demo, monkeypatch):
    from reviewloop.llm.anthropic_provider import AnthropicLLM

    calls = []

    class FakeMessages:
        def create(self, **kw):
            calls.append(kw)
            usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0, cache_read_input_tokens=0)
            if len(calls) == 1:
                return SimpleNamespace(stop_reason="tool_use", usage=usage, content=[
                    _Block(type="tool_use", id="t1", name="who_calls", input={"ref": "get_voucher"})])
            return SimpleNamespace(stop_reason="end_turn", usage=usage, content=[_Block(type="text", text='{"findings": []}')])

    llm = AnthropicLLM.__new__(AnthropicLLM)
    from reviewloop.llm.base import LLM

    LLM.__init__(llm, demo, get_db(demo.db_path))
    llm.client = SimpleNamespace(messages=FakeMessages())
    seen = []
    tool = Tool("who_calls", "x", {"type": "object", "properties": {"ref": {"type": "string"}}},
                lambda ref: seen.append(ref) or [{"id": "caller"}])
    res = llm.run_agent("skill:test", "sys", "prompt", [tool], cache_prefix="PETA SISTEM")
    assert seen == ["get_voucher"] and res.text == '{"findings": []}'
    assert calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}
    tool_result = calls[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "t1"
    assert llm.usage.input_tokens == 20


# ---------------------------------------------------------------------------
# MCP source against a real stdio MCP server
# ---------------------------------------------------------------------------

def test_mcp_source(demo, tmp_path):
    server = tmp_path / "srv.py"
    server.write_text(textwrap.dedent('''
        try:
            from mcp.server.mcpserver import MCPServer as Server   # mcp >= 2
        except ImportError:
            from mcp.server.fastmcp import FastMCP as Server      # mcp 1.x
        mcp = Server("tickets")

        @mcp.tool()
        def search_issues(query: str) -> str:
            return f"PAY-42: voucher cap harus per merchant (query={query})"

        mcp.run()
    '''))
    demo.config["sources"]["mcp"] = [{"name": "tickets", "command": sys.executable, "args": [str(server)],
                                      "tools": [{"tool": "search_issues", "args": {"query": "{query}"}}]}]
    from reviewloop.sources.mcp_source import gather_mcp

    docs, errors = gather_mcp(demo, "voucher")
    assert not errors, errors
    assert docs and "PAY-42" in docs[0].text and "query=voucher" in docs[0].text


# ---------------------------------------------------------------------------
# replay + Propose–Probe–Compose + approval-gated adoption
# ---------------------------------------------------------------------------

def test_replay_and_harness_improvement_cycle(demo):
    db = get_db(demo.db_path)
    index_all(demo, db)
    pay = demo.repo("payments").path
    base, head = git(pay, "rev-parse", "main").strip(), git(pay, "rev-parse", "feature/voucher-cap").strip()
    rd = demo.path("replay")
    for split in ("train", "heldout"):
        (rd / f"voucher-{split}.yaml").write_text(textwrap.dedent(f"""
            id: voucher-{split}
            repo: payments
            base: {base}
            head: {head}
            split: {split}
            expected:
              - {{category: "security/sql-injection", path: "app/vouchers.py"}}
              - {{category: "contract/removed-symbol"}}
              - {{category: "db/destructive-migration"}}
            relevant_files: ["app/vouchers.py", "checkout-web:src/api.ts"]
        """))
    base_metrics = run_replay(demo)
    assert base_metrics["recall"] == 1.0 and base_metrics["retrieval_recall"] == 1.0
    assert base_metrics["precision"] < 1.0      # extra findings count against strict precision
    # one dismissal is below the immediate FP-memory threshold, but enough to *propose* a durable rule,
    # which the probe then validates on the replay set
    ctx = run_scan(demo, ScanTarget(kind="local", repo="payments", base="main", head="feature/voucher-cap"))
    noisy = next(f for f in ctx.findings if f.category == "supply-chain/new-dependency")
    record_feedback(db, noisy.id, "dismissed", "info dependency tidak perlu di PR", "lead")
    edits = H.propose(demo, db)
    assert any(e["op"] == "suppress" and e["category"] == "supply-chain/new-dependency" for e in edits)
    summary = H.probe_and_compose(demo, edits, run_replay=lambda h, split: run_replay(demo, split=split, harness=h,
                                                                                     record=False))
    assert summary["lesson"], summary
    aid = AQ.enqueue_lesson(db, summary["lesson"], {})
    assert H.load_harness(demo)["suppress"] == []          # nothing changes before approval
    AQ.approve(demo, db, aid, "lead")
    assert H.load_harness(demo)["suppress"], "lesson adopted after approval"
    after = run_replay(demo)
    assert after["precision"] > base_metrics["precision"] and after["recall"] == 1.0


# ---------------------------------------------------------------------------
# glossary: publish gate, leak check, static site
# ---------------------------------------------------------------------------

def test_glossary_publish_gate_and_site(demo, tmp_path):
    db = get_db(demo.db_path)
    index_all(demo, db)
    leaky = GL.new_draft("Voucher ledger", "Buku besar voucher di payments-service, host ledger.internal")
    leaky.status = "verified"
    GL.save_term(demo, leaky)
    ok = GL.new_draft("Merchant cap", "Batas diskon maksimum per merchant untuk satu transaksi.")
    ok.status = "verified"
    GL.save_term(demo, ok)
    a1 = AQ.enqueue_glossary_publish(demo, db, leaky.slug)
    a2 = AQ.enqueue_glossary_publish(demo, db, ok.slug)
    r1 = AQ.approve(demo, db, a1, "lead")
    r2 = AQ.approve(demo, db, a2, "lead")
    assert r1["status"] == "failed" and "leak check" in r1["result"]
    assert r2["status"] == "published" and GL.get_term(demo, ok.slug).visibility == "public"
    out = build_site(demo, db, tmp_path / "site")
    index = json.loads((tmp_path / "site" / "index.json").read_text())
    slugs = {t["slug"] for t in index}
    assert "merchant-cap" in slugs and "sql-injection" in slugs and "voucher-ledger" not in slugs
    assert (tmp_path / "site" / "merchant-cap" / "index.html").exists() and out["published"] == len(index)


# ---------------------------------------------------------------------------
# dashboard: CSRF-protected approval + webhook signature
# ---------------------------------------------------------------------------

def test_dashboard_approval_and_webhook(demo, monkeypatch):
    db = get_db(demo.db_path)
    index_all(demo, db)
    run_scan(demo, ScanTarget(kind="local", repo="payments", base="main", head="feature/voucher-cap"))
    term = GL.new_draft("Merchant cap", "Batas diskon maksimum per merchant.")
    term.status = "verified"
    GL.save_term(demo, term)
    AQ.enqueue_glossary_publish(demo, db, term.slug)
    app = create_app(demo)
    c = TestClient(app)
    page = c.get("/queue").text
    token = page.split('name="token" value="')[1].split('"')[0]
    aid = AQ.pending(db)[0]["id"]
    assert c.post(f"/queue/{aid}/approve", data={"token": "wrong"}).status_code == 403
    r = c.post(f"/queue/{aid}/approve", data={"token": token}, follow_redirects=False)
    assert r.status_code == 303 and db.one("SELECT status FROM actions WHERE id = ?", (aid,))["status"] == "published"
    for path in ("/", "/scan/1", "/knowledge", "/glossary", "/security", "/harness", "/metrics", "/activity", "/questions"):
        assert c.get(path).status_code == 200, path
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s3cret")
    body = json.dumps({"action": "closed", "number": 1, "repository": {"full_name": "acme/payments-service"}}).encode()
    assert c.post("/webhook/github", content=body, headers={"X-Hub-Signature-256": "sha256=bad",
                                                            "X-GitHub-Event": "pull_request"}).status_code == 401
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    r = c.post("/webhook/github", content=body, headers={"X-Hub-Signature-256": sig, "X-GitHub-Event": "pull_request"})
    assert r.status_code == 200 and "ignored" in r.json()
    body = json.dumps({"action": "opened", "number": 1, "repository": {"full_name": "acme/unknown"}}).encode()
    sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    r = c.post("/webhook/github", content=body, headers={"X-Hub-Signature-256": sig, "X-GitHub-Event": "pull_request"})
    assert r.status_code == 200 and "acme/unknown" in r.json()["ignored"]
