"""Local dashboard (FastAPI + Jinja2) and GitHub webhook receiver."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ..approval import queue as AQ
from ..db import get_db, loads
from ..knowledge import glossary as GL
from ..knowledge import openspec, sidecar
from ..knowledge.business import load_business, load_org
from ..knowledge.lessons import load_lessons
from ..learning.feedback import answer_question, record_feedback
from ..learning.harness import load_harness
from ..learning.metrics import compute as compute_metrics
from ..mdlite import to_html
from ..util import ReviewLoopError, current_user

TEMPLATES = Path(__file__).parent / "templates"


def create_app(ws) -> FastAPI:
    app = FastAPI(title="ReviewLoop", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(TEMPLATES))
    templates.env.filters["md"] = lambda s: to_html(s or "")
    templates.env.filters["loads"] = lambda s: loads(s, {})
    templates.env.filters["pretty"] = lambda o: json.dumps(o, ensure_ascii=False, indent=2, default=str)
    db = get_db(ws.db_path)
    csrf = secrets.token_hex(16)
    scan_lock = threading.Lock()

    def user(request: Request) -> str:
        return request.cookies.get("rl_user") or current_user()

    def render(request: Request, name: str, **ctx):
        pending = db.one("SELECT COUNT(*) c FROM actions WHERE status = 'pending'")["c"]
        return templates.TemplateResponse(request, name, {"request": request, "csrf": csrf, "user": user(request),
                                                          "pending_count": pending, "lang": ws.get("language", "id"), **ctx})

    def check(token: str):
        if not hmac.compare_digest(token or "", csrf):
            raise HTTPException(403, "token CSRF tidak valid")

    # ---------------------------------------------------------------- pages
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        scans = db.query("SELECT * FROM scans WHERE status != 'replay' ORDER BY id DESC LIMIT 30")
        m = compute_metrics(ws, db)
        return render(request, "home.html", scans=scans, m=m)

    @app.get("/activity", response_class=HTMLResponse)
    def activity(request: Request):
        rows = db.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT 300")
        return render(request, "activity.html", rows=rows)

    @app.get("/queue", response_class=HTMLResponse)
    def queue(request: Request):
        return render(request, "queue.html", actions=AQ.pending(db))

    @app.post("/queue/{action_id}/approve")
    def approve(request: Request, action_id: int, token: str = Form(""), body: str = Form(None)):
        check(token)
        try:
            AQ.approve(ws, db, action_id, user(request), body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return RedirectResponse(request.headers.get("referer") or "/queue", status_code=303)

    @app.post("/queue/{action_id}/reject")
    def reject(request: Request, action_id: int, token: str = Form(""), reason: str = Form("")):
        check(token)
        try:
            AQ.reject(ws, db, action_id, user(request), reason)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return RedirectResponse(request.headers.get("referer") or "/queue", status_code=303)

    @app.get("/scan/{scan_id}", response_class=HTMLResponse)
    def scan(request: Request, scan_id: int):
        s = db.one("SELECT * FROM scans WHERE id = ?", (scan_id,))
        if not s:
            raise HTTPException(404)
        meta = loads(s["meta"], {})
        report = Path(s["report_path"]).read_text(encoding="utf-8") if s["report_path"] and Path(s["report_path"]).exists() else ""
        findings = db.query("SELECT * FROM findings WHERE scan_id = ? ORDER BY CASE severity WHEN 'blocker' THEN 0 "
                            "WHEN 'major' THEN 1 WHEN 'minor' THEN 2 WHEN 'nit' THEN 3 ELSE 4 END, confidence DESC", (scan_id,))
        qs = db.query("SELECT * FROM questions WHERE scan_id = ?", (scan_id,))
        actions = db.query("SELECT * FROM actions WHERE scan_id = ? ORDER BY id", (scan_id,))
        for a in actions:
            a["payload"] = loads(a["payload"], {})
        return render(request, "scan.html", s=s, meta=meta, report=report, findings=findings, questions=qs,
                      actions=actions, graph=meta.get("graph") or [])

    @app.post("/finding/{fid}/feedback")
    def feedback(request: Request, fid: int, token: str = Form(""), reaction: str = Form(...), reason: str = Form("")):
        check(token)
        record_feedback(db, fid, reaction, reason, user(request))
        return RedirectResponse(request.headers.get("referer") or "/", status_code=303)

    @app.get("/questions", response_class=HTMLResponse)
    def questions(request: Request):
        rows = db.query("SELECT q.*, s.pr_key FROM questions q LEFT JOIN scans s ON s.id = q.scan_id ORDER BY q.id DESC LIMIT 200")
        return render(request, "questions.html", rows=rows)

    @app.post("/questions/{qid}/answer")
    def answer(request: Request, qid: int, token: str = Form(""), answer: str = Form(...)):
        check(token)
        answer_question(ws, db, qid, answer, user(request))
        return RedirectResponse(request.headers.get("referer") or "/questions", status_code=303)

    @app.get("/knowledge", response_class=HTMLResponse)
    def knowledge(request: Request):
        specs = []
        for sp in openspec.list_specs(ws):
            meta = sidecar.load_meta(ws, sp.capability)
            specs.append({"spec": sp, "meta": meta})
        caps_with_meta = sidecar.all_meta(ws)
        changes = openspec.list_changes(ws)
        dossiers = sorted(p.stem for p in ws.path("dossiers").glob("*.md")) if ws.path("dossiers").exists() else []
        return render(request, "knowledge.html", specs=specs, changes=changes, business=load_business(ws),
                      org=load_org(ws), metas=caps_with_meta, dossiers=dossiers,
                      repos=db.query("SELECT * FROM repos"))

    @app.get("/dossier/{cap}", response_class=HTMLResponse)
    def dossier(request: Request, cap: str):
        p = ws.path("dossiers", f"{cap}.md")
        if not p.exists():
            raise HTTPException(404)
        return render(request, "doc.html", title=f"Dossier {cap}", body=p.read_text(encoding="utf-8"))

    @app.get("/change/{cid}", response_class=HTMLResponse)
    def change(request: Request, cid: str):
        ch = openspec.read_change(ws, cid)
        if not ch:
            raise HTTPException(404)
        body = f"# Change {cid}\n\n{ch.proposal}\n\n{ch.design}\n\n{ch.tasks}\n\n" + "\n".join(
            f"## Delta: {d.capability}\n\n{d.render()}" for d in ch.deltas)
        return render(request, "doc.html", title=f"Change {cid}", body=body)

    @app.get("/glossary", response_class=HTMLResponse)
    def glossary(request: Request, q: str = ""):
        terms = GL.load_terms(ws)
        if q:
            terms = [t for t in terms if q.lower() in (t.term + " " + " ".join(t.aliases) + " " + t.definition).lower()]
        known = GL.understood(db, user(request))
        return render(request, "glossary.html", terms=terms, known=known, q=q)

    @app.get("/glossary/{slug}", response_class=HTMLResponse)
    def term(request: Request, slug: str):
        t = GL.get_term(ws, slug)
        if not t:
            raise HTTPException(404)
        from ..approval.publishers import internal_names

        issues = GL.leak_check(t, internal_names(ws, db)) if t.visibility != "public" else []
        return render(request, "term.html", t=t, known=slug in GL.understood(db, user(request)),
                      public_url=GL.public_url(ws, t), issues=issues)

    @app.post("/glossary/{slug}/understood")
    def understood(request: Request, slug: str, token: str = Form(""), value: str = Form("1")):
        check(token)
        GL.mark_understood(db, user(request), slug, value == "1")
        return RedirectResponse(request.headers.get("referer") or "/glossary", status_code=303)

    @app.post("/glossary/{slug}/publish")
    def request_publish(request: Request, slug: str, token: str = Form("")):
        check(token)
        AQ.enqueue_glossary_publish(ws, db, slug)
        return RedirectResponse("/queue", status_code=303)

    @app.get("/security", response_class=HTMLResponse)
    def security(request: Request):
        rows = db.query("SELECT f.*, s.pr_key FROM findings f JOIN scans s ON s.id = f.scan_id WHERE s.status != 'replay' AND "
                        "(f.category LIKE 'security/%' OR f.category LIKE 'supply-chain/%' OR f.category LIKE 'sast/%' "
                        "OR f.category LIKE 'iac/%') ORDER BY f.id DESC LIMIT 300")
        scans = db.query("SELECT id, pr_key, meta FROM scans WHERE status = 'done' ORDER BY id DESC LIMIT 20")
        return render(request, "security.html", rows=rows, scans=scans)

    @app.get("/harness", response_class=HTMLResponse)
    def harness(request: Request):
        runs = db.query("SELECT * FROM harness_runs ORDER BY id DESC LIMIT 30")
        fp = db.query("SELECT * FROM fp_patterns ORDER BY count DESC LIMIT 50")
        return render(request, "harness.html", h=load_harness(ws), lessons=load_lessons(ws), runs=runs, fp=fp)

    @app.get("/metrics", response_class=HTMLResponse)
    def metrics(request: Request):
        return render(request, "metrics.html", m=compute_metrics(ws, db))

    @app.post("/whoami")
    def whoami(request: Request, name: str = Form(...), token: str = Form("")):
        check(token)
        r = RedirectResponse(request.headers.get("referer") or "/", status_code=303)
        r.set_cookie("rl_user", name.strip()[:60], httponly=True, samesite="strict")
        return r

    @app.get("/api/metrics")
    def api_metrics():
        return JSONResponse(compute_metrics(ws, db))

    # ---------------------------------------------------------------- webhook
    @app.post("/webhook/github")
    async def webhook(request: Request, background: BackgroundTasks):
        secret = os.environ.get("GITHUB_WEBHOOK_SECRET")
        raw = await request.body()
        if not secret:
            raise HTTPException(503, "GITHUB_WEBHOOK_SECRET belum di-set")
        sig = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise HTTPException(401, "signature tidak valid")
        event = request.headers.get("X-GitHub-Event", "")
        data = json.loads(raw or b"{}")
        if event != "pull_request" or data.get("action") not in ("opened", "synchronize", "reopened", "ready_for_review"):
            return {"ignored": event}
        repo_full = data["repository"]["full_name"]
        number = data["number"]
        try:
            ws.repo(repo_full)
        except ReviewLoopError:
            return {"ignored": f"repo {repo_full} tidak ada di config"}

        def job():
            from ..review.engine import run_scan
            from ..review.models import ScanTarget

            with scan_lock:
                try:
                    run_scan(ws, ScanTarget(kind="github", repo=repo_full, pr=number), reviewer="webhook")
                except Exception as e:  # recorded in scans/audit by run_scan
                    db.audit("webhook", "scan.error", f"{repo_full}#{number}", str(e))

        background.add_task(job)
        return {"queued": f"{repo_full}#{number}"}

    return app
