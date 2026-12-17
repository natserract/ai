"""Dependency & supply-chain security for a PR.

* CVEs via OSV.dev (covers GitHub Advisory DB, PyPI, npm, Go, Maven, ...)
* Prioritisation: reachability from the code graph, EPSS score, CISA KEV membership
* Supply chain: new dependencies, typosquatting, unpinned versions
* External scanners when installed: osv-scanner, gitleaks, semgrep, trivy
Network failures are reported as "unavailable", never as "clean".
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from ..graph.manifests import Dependency, import_name_candidates, is_manifest, parse_manifest
from ..review.models import Finding
from ..util import levenshtein

OSV_API = "https://api.osv.dev/v1"
EPSS_API = "https://api.first.org/data/v1/epss"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"

POPULAR = {
    "PyPI": ["requests", "numpy", "pandas", "django", "flask", "fastapi", "pydantic", "sqlalchemy", "boto3", "urllib3",
             "pyyaml", "cryptography", "pillow", "pytest", "jinja2", "httpx", "celery", "redis", "psycopg2", "setuptools",
             "matplotlib", "scipy", "aiohttp", "gunicorn", "uvicorn", "python-dateutil", "beautifulsoup4", "lxml"],
    "npm": ["react", "react-dom", "lodash", "express", "axios", "moment", "next", "vue", "typescript", "webpack",
            "jest", "chalk", "commander", "dotenv", "uuid", "debug", "body-parser", "cors", "jsonwebtoken", "mongoose",
            "eslint", "prettier", "rxjs", "zod", "dayjs", "nodemon", "socket.io", "request", "colors", "yargs"],
    "Go": ["github.com/gin-gonic/gin", "github.com/gorilla/mux", "github.com/stretchr/testify", "github.com/sirupsen/logrus",
           "github.com/spf13/cobra", "go.uber.org/zap", "github.com/go-redis/redis", "gorm.io/gorm"],
}
SEV_MAP = {"CRITICAL": "blocker", "HIGH": "major", "MODERATE": "minor", "MEDIUM": "minor", "LOW": "nit"}
ORDER = ["nit", "minor", "major", "blocker"]


def _bump(sev: str, n: int) -> str:
    i = ORDER.index(sev) if sev in ORDER else 1
    return ORDER[max(0, min(len(ORDER) - 1, i + n))]


# ---------------------------------------------------------------------------
# data sources (with small on-disk cache)
# ---------------------------------------------------------------------------

def _cache_get(ws, name: str, max_age: int):
    p = ws.cache_dir / name
    if p.exists() and time.time() - p.stat().st_mtime < max_age:
        try:
            return json.loads(p.read_text())
        except ValueError:
            return None
    return None


def _cache_put(ws, name: str, data) -> None:
    (ws.cache_dir / name).write_text(json.dumps(data))


def osv_query(ws, deps: list[Dependency]) -> tuple[dict[str, list[dict]], str | None]:
    """Returns {dep_key: [vuln...]} and an error string if OSV was unreachable."""
    queries = [{"package": {"name": d.name, "ecosystem": d.ecosystem}, **({"version": d.version} if d.version else {})}
               for d in deps]
    if not queries:
        return {}, None
    try:
        r = httpx.post(f"{OSV_API}/querybatch", json={"queries": queries}, timeout=30)
        r.raise_for_status()
        results = r.json().get("results", [])
    except Exception as e:
        return {}, f"OSV tidak dapat dihubungi: {e}"
    out: dict[str, list[dict]] = {}
    for d, res in zip(deps, results):
        vulns = []
        for v in (res or {}).get("vulns", [])[:10]:
            detail = _cache_get(ws, f"osv-{v['id']}.json", 7 * 86400)
            if detail is None:
                try:
                    detail = httpx.get(f"{OSV_API}/vulns/{v['id']}", timeout=20).json()
                    _cache_put(ws, f"osv-{v['id']}.json", detail)
                except Exception:
                    detail = {"id": v["id"]}
            vulns.append(detail)
        if vulns:
            out[f"{d.ecosystem}:{d.name}"] = vulns
    return out, None


def epss_scores(ws, cves: list[str]) -> dict[str, float]:
    if not cves or not ws.get("security.epss_kev", True):
        return {}
    try:
        r = httpx.get(EPSS_API, params={"cve": ",".join(cves[:100])}, timeout=20)
        return {row["cve"]: float(row["epss"]) for row in r.json().get("data", [])}
    except Exception:
        return {}


def kev_set(ws) -> set[str]:
    if not ws.get("security.epss_kev", True):
        return set()
    data = _cache_get(ws, "kev.json", 86400)
    if data is None:
        try:
            data = httpx.get(KEV_URL, timeout=30).json()
            _cache_put(ws, "kev.json", data)
        except Exception:
            return set()
    return {v.get("cveID") for v in data.get("vulnerabilities", [])}


# ---------------------------------------------------------------------------
# reachability
# ---------------------------------------------------------------------------

def reachability(db, repo: str, dep: Dependency, focus_paths: set[str]) -> dict:
    cands = import_name_candidates(dep)
    rows = db.query("SELECT DISTINCT path, name FROM refs WHERE repo = ? AND kind = 'import'", (repo,))
    files = sorted({r["path"] for r in rows if any(r["name"] == c or r["name"].startswith(c + ".") or
                                                    r["name"].startswith(c + "/") for c in cands)})
    return {"imported": bool(files), "files": files[:10], "in_pr_scope": bool(set(files) & focus_paths)}


# ---------------------------------------------------------------------------
# PR dependency diff + supply chain
# ---------------------------------------------------------------------------

def changed_dependencies(ctx) -> list[tuple[Dependency, str | None]]:
    """(dependency in head, previous version or None if new) for manifests touched by the PR."""
    out = []
    for fd in ctx.diffs:
        if not is_manifest(fd.path) or fd.status == "deleted" or not ctx.head_root:
            continue
        p = Path(ctx.head_root) / fd.path
        if not p.exists():
            continue
        head = parse_manifest(fd.path, p.read_text(encoding="utf-8", errors="replace"))
        base_txt = ctx.base_texts.get(fd.old_path or fd.path)
        base = parse_manifest(fd.path, base_txt) if base_txt else None
        base_map = {d.name: d.version for d in (base.deps if base else [])}
        for d in head.deps if head else []:
            if d.name not in base_map:
                out.append((d, None))
            elif base_map[d.name] != d.version:
                out.append((d, base_map[d.name] or "?"))
    return out


def supply_chain_findings(ctx, changed: list[tuple[Dependency, str | None]]) -> list[Finding]:
    out = []
    for d, prev in changed:
        if prev is not None:
            continue
        pop = POPULAR.get(d.ecosystem, [])
        near = [p for p in pop if p != d.name.lower() and levenshtein(p, d.name.lower()) <= (1 if len(d.name) <= 5 else 2)]
        if near:
            out.append(Finding(skill="dependency-security", severity="major", category="supply-chain/typosquatting",
                               title=f"Nama paket `{d.name}` mirip paket populer `{near[0]}`", path=d.manifest, line=d.line,
                               evidence=f"{d.manifest}:{d.line}: {d.name}",
                               why="Paket typosquatting sering berisi malware.",
                               suggestion=f"Pastikan yang dimaksud bukan `{near[0]}`.", confidence=0.7,
                               meta={"heuristic": True}))
        out.append(Finding(skill="dependency-security", severity="info", category="supply-chain/new-dependency",
                           title=f"Dependency baru: `{d.name}`{' ' + d.version if d.version else ''}",
                           path=d.manifest, line=d.line, evidence=f"{d.manifest}:{d.line}: {d.name}",
                           why="Setiap dependency baru menambah permukaan serangan dan kewajiban lisensi.",
                           suggestion="Cek maintainer, umur paket, aktivitas rilis, dan lisensi sebelum merge.",
                           confidence=0.9, meta={"heuristic": True}))
        if d.version is None and d.ecosystem in ("PyPI", "npm"):
            out.append(Finding(skill="dependency-security", severity="nit", category="supply-chain/unpinned",
                               title=f"Versi `{d.name}` tidak dipin", path=d.manifest, line=d.line,
                               evidence=f"{d.manifest}:{d.line}", why="Build bisa berubah diam-diam saat rilis baru keluar.",
                               suggestion="Pin versi atau gunakan lockfile.", confidence=0.6, meta={"heuristic": True}))
    return out


def cve_findings(ctx, deps: list[Dependency]) -> tuple[list[Finding], dict]:
    summary = {"checked": len(deps), "vulnerable": 0, "unavailable": None}
    if not deps or not ctx.ws.get("security.use_osv_api", True):
        return [], summary
    vulns, err = osv_query(ctx.ws, deps)
    if err:
        summary["unavailable"] = err
        ctx.warnings.append(err)
        return [], summary
    cves = sorted({a for vs in vulns.values() for v in vs for a in v.get("aliases", []) if a.startswith("CVE-")})
    epss = epss_scores(ctx.ws, cves)
    kev = kev_set(ctx.ws)
    focus = set(ctx.impact.changed_files) if ctx.impact else set()
    if ctx.impact:
        focus |= {a.path for a in ctx.impact.affected if a.path}
    out = []
    for d in deps:
        vs = vulns.get(f"{d.ecosystem}:{d.name}")
        if not vs:
            continue
        summary["vulnerable"] += 1
        reach = reachability(ctx.db, ctx.repo_name, d, focus)
        for v in vs:
            ids = [v.get("id", "?")] + [a for a in v.get("aliases", []) if a.startswith("CVE-")]
            cve = next((i for i in ids if i.startswith("CVE-")), ids[0])
            sev_label = ((v.get("database_specific") or {}).get("severity") or "").upper()
            sev = SEV_MAP.get(sev_label, "minor")
            notes = []
            if cve in kev:
                sev = "blocker"
                notes.append("ada di CISA KEV (sudah dieksploitasi)")
            e = epss.get(cve)
            if e is not None:
                notes.append(f"EPSS {e:.3f}")
                if e >= 0.1:
                    sev = _bump(sev, 1)
            if not reach["imported"]:
                sev = _bump(sev, -1)
                notes.append("tidak terlihat di-import (reachability rendah)")
            else:
                notes.append("di-import di: " + ", ".join(reach["files"][:5]))
            fixed = []
            for aff in v.get("affected", []):
                for rng in aff.get("ranges", []):
                    fixed += [ev["fixed"] for ev in rng.get("events", []) if "fixed" in ev]
            out.append(Finding(
                skill="dependency-security", severity=sev, category="security/vulnerable-dependency",
                title=f"{cve} pada `{d.name}`{' ' + d.version if d.version else ''}", path=d.manifest, line=d.line,
                body=(v.get("summary") or v.get("details", "")[:300]),
                evidence=f"{d.manifest}:{d.line}: {d.name} {d.version or ''} — " + "; ".join(notes),
                why="Dependency dengan kerentanan publik bisa dieksploitasi lewat aplikasi ini.",
                suggestion=(f"Naikkan ke versi {', '.join(sorted(set(fixed))[:3])}" if fixed else "Cari versi yang sudah diperbaiki atau mitigasi."),
                confidence=0.9 if reach["imported"] else 0.6, cwe=None,
                meta={"osv_id": v.get("id"), "aliases": v.get("aliases", []), "epss": e, "kev": cve in kev,
                      "reachability": reach}))
    return out, summary


# ---------------------------------------------------------------------------
# external tools
# ---------------------------------------------------------------------------

def _run(cmd: list[str], cwd: Path, timeout: int = 300) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def external_scanners(ctx) -> tuple[list[Finding], dict]:
    root = Path(ctx.head_root) if ctx.head_root else None
    tools = ctx.ws.get("security.external_tools", [])
    changed = [fd.path for fd in ctx.diffs if fd.status != "deleted"]
    changed_lines = {fd.path: set(fd.added) for fd in ctx.diffs}
    report = {}
    out: list[Finding] = []
    if not root:
        return out, report
    if "semgrep" in tools and shutil.which("semgrep") and changed:
        code, txt = _run(["semgrep", "scan", "--json", "--quiet", "--config", ctx.ws.get("security.semgrep_config", "auto"),
                          *changed], root)
        report["semgrep"] = "ok" if code in (0, 1) else f"error {code}"
        try:
            for r in json.loads(txt).get("results", []):
                ln = (r.get("start") or {}).get("line")
                if ln not in changed_lines.get(r.get("path"), set()):
                    continue
                extra = r.get("extra") or {}
                sev = {"ERROR": "major", "WARNING": "minor", "INFO": "nit"}.get(extra.get("severity", ""), "minor")
                cwe = ((extra.get("metadata") or {}).get("cwe") or [None])
                out.append(Finding(skill="dependency-security", severity=sev, category=f"sast/{r.get('check_id', '').split('.')[-1]}",
                                   title=extra.get("message", "Semgrep finding")[:160], path=r.get("path"), line=ln,
                                   evidence=f"{r.get('path')}:{ln}: {(extra.get('lines') or '').strip()[:200]}",
                                   why="Ditemukan oleh rule Semgrep " + r.get("check_id", ""), confidence=0.75,
                                   cwe=(cwe[0].split(":")[0] if isinstance(cwe, list) and cwe and cwe[0] else None),
                                   meta={"tool": "semgrep"}))
        except ValueError:
            pass
    if "gitleaks" in tools and shutil.which("gitleaks"):
        out_file = Path(ctx.ws.cache_dir) / f"gitleaks-{ctx.scan_id}.json"
        code, _ = _run(["gitleaks", "dir", str(root), "--report-format", "json", "--report-path", str(out_file),
                        "--no-banner", "--exit-code", "0"], root)
        if code != 0:
            code, _ = _run(["gitleaks", "detect", "--no-git", "--source", str(root), "--report-format", "json",
                            "--report-path", str(out_file), "--exit-code", "0"], root)
        report["gitleaks"] = "ok" if code == 0 else f"error {code}"
        if out_file.exists():
            for r in json.loads(out_file.read_text() or "[]"):
                path = r.get("File", "")
                path = str(Path(path).relative_to(root)) if path.startswith(str(root)) else path
                if r.get("StartLine") in changed_lines.get(path, set()):
                    out.append(Finding(skill="dependency-security", severity="blocker", category="security/hardcoded-secret",
                                       title=f"Secret terdeteksi gitleaks ({r.get('RuleID')})", path=path, line=r.get("StartLine"),
                                       evidence=f"{path}:{r.get('StartLine')} (nilai disamarkan)", cwe="CWE-798",
                                       why="Kredensial di repo bisa disalahgunakan.",
                                       suggestion="Rotasi kredensial dan pindahkan ke secret manager.", confidence=0.9,
                                       meta={"tool": "gitleaks"}))
    if "trivy" in tools and shutil.which("trivy") and any(p.endswith(("Dockerfile", ".tf", ".yaml", ".yml")) for p in changed):
        code, txt = _run(["trivy", "fs", "--quiet", "--format", "json", "--scanners", "misconfig", str(root)], root, 600)
        report["trivy"] = "ok" if code == 0 else f"error {code}"
        try:
            for res in json.loads(txt).get("Results", []) or []:
                if res.get("Target") not in changed:
                    continue
                for m in res.get("Misconfigurations", []) or []:
                    sev = SEV_MAP.get(m.get("Severity", ""), "minor")
                    out.append(Finding(skill="dependency-security", severity=sev, category="iac/misconfiguration",
                                       title=m.get("Title", "Misconfiguration")[:160], path=res.get("Target"),
                                       line=(m.get("CauseMetadata") or {}).get("StartLine"),
                                       evidence=f"{res.get('Target')}: {m.get('ID')} {m.get('Message', '')[:160]}",
                                       why=m.get("Description", "")[:300], suggestion=m.get("Resolution", ""),
                                       confidence=0.8, meta={"tool": "trivy"}))
        except ValueError:
            pass
    if "osv-scanner" in tools and shutil.which("osv-scanner"):
        report["osv-scanner"] = "tersedia (dipakai lewat `reviewloop security`)"
    return out, report


def run_security(ctx) -> list[Finding]:
    changed = changed_dependencies(ctx)
    findings = supply_chain_findings(ctx, changed)
    cve, summary = cve_findings(ctx, [d for d, _ in changed])
    findings += cve
    ext, report = external_scanners(ctx)
    findings += ext
    ctx.security = {"dependencies": summary, "changed_dependencies": [f"{d.name} {prev or 'baru'} → {d.version}" for d, prev in changed],
                    "tools": report}
    return findings


def full_dependency_scan(ws, db, repo_name: str, root: Path) -> dict:
    """Whole-repo CVE scan (CLI `reviewloop security`)."""
    from ..review.models import ScanContext, ScanTarget

    deps = []
    for p in root.rglob("*"):
        if p.is_file() and is_manifest(p.name) and "node_modules" not in p.parts:
            m = parse_manifest(p.relative_to(root).as_posix(), p.read_text(encoding="utf-8", errors="replace"))
            if m:
                deps += m.deps
    ctx = ScanContext(ws=ws, db=db, llm=None, target=ScanTarget(kind="local", repo=repo_name), repo_name=repo_name,
                      head_root=root)
    findings, summary = cve_findings(ctx, deps)
    return {"summary": summary, "findings": [f.__dict__ for f in findings], "warnings": ctx.warnings}
