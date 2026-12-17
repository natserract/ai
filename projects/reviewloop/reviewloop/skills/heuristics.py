"""Deterministic checks per built-in skill. They run in every mode (also offline) and give the LLM
pass a floor of evidence-backed findings. Each check cites the exact added line as evidence."""
from __future__ import annotations

import re

from ..context.redact import find_secrets
from ..graph.parser import language_for
from ..review.models import Finding, Question
from ..util import glob_match

CODE_EXT = (".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".rb", ".php", ".cs", ".kt")


def _added_lines(ctx, code_only: bool = True):
    for fd in ctx.diffs:
        if code_only and not fd.path.endswith(CODE_EXT):
            continue
        for ln, text in sorted(fd.added.items()):
            yield fd, ln, text


def _f(skill, sev, cat, title, fd, ln, text, why, suggestion, conf, cwe=None, body="") -> Finding:
    return Finding(skill=skill, severity=sev, category=cat, title=title, body=body or why, path=fd.path, line=ln,
                   evidence=f"{fd.path}:{ln}: {text.strip()[:200]}", why=why, suggestion=suggestion, confidence=conf,
                   cwe=cwe, meta={"heuristic": True})


# ---------------------------------------------------------------------------
# security-review
# ---------------------------------------------------------------------------

SEC_RULES = [
    ("sql-injection", "major", "CWE-89", 0.8,
     re.compile(r"(execute|executemany|query|raw|prepare)\s*\(\s*(f[\"']|[\"'][^\"']*[\"']\s*(%|\+|\.format\())", re.I),
     "Query SQL disusun dari string yang digabung dengan input",
     "Input bisa mengubah struktur query (SQL injection).", "Pakai parameter binding / placeholder dari driver DB."),
    ("sql-injection", "major", "CWE-89", 0.7,
     re.compile(r"[\"'`]\s*(SELECT|INSERT|UPDATE|DELETE)\b[^\"'`]*[\"'`]?\s*(\+|%\s|\.format\()|\$\{[^}]+\}[^`]*\b(WHERE|VALUES)\b|`[^`]*\b(SELECT|INSERT|UPDATE|DELETE)\b[^`]*\$\{", re.I),
     "String SQL dirangkai dengan variabel",
     "Penggabungan string ke SQL rawan SQL injection.", "Gunakan query berparameter."),
    ("command-injection", "major", "CWE-78", 0.75,
     re.compile(r"shell\s*=\s*True|os\.system\(|os\.popen\(|child_process\.(exec|execSync)\(|Runtime\.getRuntime\(\)\.exec\("),
     "Perintah shell dijalankan dari kode",
     "Jika ada input pengguna di perintah, penyerang bisa menjalankan perintah apa pun.",
     "Gunakan daftar argumen tanpa shell (mis. subprocess.run([...], shell=False)) dan validasi input."),
    ("code-injection", "major", "CWE-95", 0.75, re.compile(r"(?<![\w.])eval\s*\(|new\s+Function\s*\(|\bexec\s*\((?!ute)"),
     "Eksekusi kode dinamis (eval/exec)", "Kode dinamis dari input bisa dieksekusi penyerang.",
     "Hindari eval/exec; gunakan parser atau mapping eksplisit."),
    ("tls-verification", "major", "CWE-295", 0.85,
     re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0"),
     "Verifikasi sertifikat TLS dimatikan", "Koneksi rentan man-in-the-middle.",
     "Aktifkan verifikasi TLS; pakai CA bundle internal bila perlu."),
    ("insecure-deserialization", "major", "CWE-502", 0.7,
     re.compile(r"pickle\.loads?\(|yaml\.load\((?![^)]*SafeLoader)|ObjectInputStream\(|marshal\.loads\("),
     "Deserialisasi data yang tidak aman", "Data yang dideserialisasi bisa menjalankan kode.",
     "Gunakan format aman (JSON) atau yaml.safe_load."),
    ("weak-crypto", "minor", "CWE-327", 0.6, re.compile(r"hashlib\.(md5|sha1)\(|createHash\(\s*['\"](md5|sha1)['\"]|MessageDigest\.getInstance\(\s*\"(MD5|SHA-1)\""),
     "Algoritma hash lemah (MD5/SHA-1)", "MD5/SHA-1 tidak aman untuk password atau tanda tangan.",
     "Gunakan SHA-256 untuk integritas atau bcrypt/argon2 untuk password."),
    ("xss", "major", "CWE-79", 0.7, re.compile(r"\.innerHTML\s*=|dangerouslySetInnerHTML|document\.write\(|\|\s*safe\b|mark_safe\("),
     "HTML dirender tanpa escaping", "Data pengguna bisa dieksekusi sebagai script (XSS).",
     "Escape output atau gunakan textContent / sanitizer."),
    ("sensitive-logging", "major", "CWE-532", 0.6,
     re.compile(r"(log(ger)?\.(info|debug|warn|warning|error)|console\.log|print|fmt\.Print\w*)\s*\(.*\b(password|passwd|token|secret|nik|cvv|card_number|otp|pin)\b", re.I),
     "Data sensitif ditulis ke log", "Log sering bisa dibaca banyak orang dan disimpan lama.",
     "Hapus atau samarkan field sensitif sebelum logging."),
    ("ssrf", "major", "CWE-918", 0.6,
     re.compile(r"(requests|httpx|axios|fetch|http\.Get|urlopen)\W.*\b(request\.(args|GET|json|form|query_params)|req\.(query|body|params)|params\[|query\[)"),
     "URL request keluar berasal dari input pengguna", "Server bisa dipaksa mengakses alamat internal (SSRF).",
     "Validasi URL dengan allowlist host dan blokir IP privat/metadata."),
    ("http-timeout", "minor", None, 0.55, re.compile(r"requests\.(get|post|put|patch|delete)\((?![^)]*timeout)"),
     "HTTP call tanpa timeout", "Tanpa timeout, thread bisa menggantung saat layanan lain lambat.",
     "Tambahkan parameter timeout."),
]
ROUTE_LINE = re.compile(r"@(app|router|bp|api)\.(get|post|put|patch|delete|route)\(|\b(app|router)\.(get|post|put|patch|delete)\(\s*['\"]|@(Get|Post|Put|Patch|Delete|Request)Mapping")
AUTH_HINT = re.compile(r"auth|login_required|permission|Depends\(|requires_|jwt|session|guard|middleware|@Secured|@PreAuthorize|is_authenticated|current_user", re.I)


def security_review(ctx, skill: str) -> list[Finding]:
    out = []
    seen = set()
    for fd, ln, text in _added_lines(ctx):
        if fd.path.startswith(("test", "tests/")) or "/test" in fd.path or ".test." in fd.path or "_test." in fd.path:
            continue
        for cat, sev, cwe, conf, rx, title, why, fix in SEC_RULES:
            if rx.search(text) and (fd.path, ln, cat) not in seen:
                seen.add((fd.path, ln, cat))
                out.append(_f(skill, sev, f"security/{cat}", title, fd, ln, text, why, fix, conf, cwe))
        if ROUTE_LINE.search(text):
            window = "\n".join(fd.added.get(i, "") for i in range(ln - 3, ln + 8))
            if not AUTH_HINT.search(window):
                out.append(_f(skill, "minor", "security/authz", "Endpoint baru tanpa tanda otorisasi yang terlihat", fd, ln,
                              text, "Endpoint baru tanpa pengecekan otorisasi bisa membuka data ke pengguna yang salah (IDOR).",
                              "Pastikan ada middleware/decorator auth dan pengecekan kepemilikan data.", 0.45, "CWE-862"))
    for fd in ctx.diffs:
        for ln, text in fd.added.items():
            for kind, val in find_secrets(text):
                out.append(_f(skill, "blocker", "security/hardcoded-secret", f"Secret tertulis di kode ({kind})", fd, ln,
                              text.replace(val, "[REDACTED]"), "Kredensial di repo bisa dipakai siapa pun yang membaca repo.",
                              "Hapus dari kode, rotasi kredensial, pindahkan ke secret manager/env.", 0.9, "CWE-798"))
    return out


# ---------------------------------------------------------------------------
# db-migration-review
# ---------------------------------------------------------------------------
MIGRATION_PATHS = ["*migrations/*", "*migration/*", "*alembic/versions/*", "*db/migrate/*", "*.sql", "*flyway/*",
                   "*liquibase/*", "*schema/*"]


def db_migration_review(ctx, skill: str) -> list[Finding]:
    out = []
    for fd in ctx.diffs:
        if not glob_match(fd.path, MIGRATION_PATHS):
            continue
        for ln, text in sorted(fd.added.items()):
            u = text.upper()
            if re.search(r"\bDROP\s+(COLUMN|TABLE)\b|drop_column\(|drop_table\(|removeColumn\(|dropTable\(", text, re.I):
                tbl = re.search(r"(?:TABLE|drop_column\(|drop_table\(|removeColumn\()\s*['\"]?(\w+)", text, re.I)
                readers = _table_users(ctx, tbl.group(1).lower()) if tbl else []
                why = "Menghapus kolom/tabel bersifat permanen; data hilang dan kode yang masih membacanya akan error."
                if readers:
                    why += " Masih dipakai oleh: " + ", ".join(readers[:6])
                out.append(_f(skill, "major", "db/destructive-migration", "Migrasi menghapus kolom/tabel", fd, ln, text, why,
                              "Lakukan bertahap: hentikan pemakaian di kode dulu, deploy, baru hapus. Siapkan backup.", 0.85))
            if re.search(r"ADD\s+COLUMN.*NOT\s+NULL", u) and "DEFAULT" not in u:
                out.append(_f(skill, "major", "db/not-null-without-default", "Kolom NOT NULL baru tanpa DEFAULT", fd, ln, text,
                              "Migrasi gagal pada tabel yang sudah berisi data, atau mengunci tabel lama.",
                              "Tambahkan DEFAULT atau isi data dulu (backfill) sebelum menambah constraint.", 0.8))
            if re.search(r"RENAME\s+(COLUMN|TO)\b|rename_column\(|renameColumn\(", text, re.I):
                out.append(_f(skill, "major", "db/rename", "Rename kolom/tabel", fd, ln, text,
                              "Kode dan service lain yang masih memakai nama lama akan gagal setelah deploy.",
                              "Pakai pola expand-contract: tambah kolom baru, dual-write, migrasi pembaca, baru hapus yang lama.", 0.75))
            if re.search(r"CREATE\s+(UNIQUE\s+)?INDEX\b(?!.*CONCURRENTLY)", u):
                out.append(_f(skill, "minor", "db/index-lock", "CREATE INDEX tanpa CONCURRENTLY", fd, ln, text,
                              "Di PostgreSQL, ini mengunci tulis ke tabel selama index dibuat.",
                              "Gunakan CREATE INDEX CONCURRENTLY untuk tabel besar.", 0.5))
    return out


def _table_users(ctx, table: str) -> list[str]:
    rows = ctx.db.query("SELECT s.repo, s.qualname FROM edges e JOIN nodes s ON s.id = e.src WHERE e.dst = ? AND "
                        "e.kind IN ('READS','WRITES')", (f"table:{table}",))
    return [f"{r['qualname']} ({r['repo']})" for r in rows]


# ---------------------------------------------------------------------------
# api-contract-review
# ---------------------------------------------------------------------------

def api_contract_review(ctx, skill: str) -> list[Finding]:
    out = []
    imp = ctx.impact
    if not imp:
        return out
    for rs in imp.removed_symbols:
        callers = [a for a in imp.affected if a.via == "CALLS_REMOVED" and a.from_id == f"removed:{rs['qualname']}"]
        if callers:
            out.append(Finding(skill=skill, severity="blocker", category="contract/removed-symbol",
                               title=f"`{rs['qualname']}` dihapus tetapi masih dipanggil",
                               body="Simbol yang dihapus masih direferensikan di: " + ", ".join(
                                   f"{c.name} ({c.repo}/{c.path}:{c.line})" for c in callers[:8]),
                               path=rs["path"], line=None,
                               evidence="; ".join(f"{c.repo}/{c.path}:{c.line}" for c in callers[:8]),
                               why="Pemanggil akan gagal saat runtime/compile.",
                               suggestion="Perbarui semua pemanggil di PR ini, atau pertahankan simbol lama sebagai deprecated.",
                               confidence=0.75, meta={"heuristic": True}))
    # endpoints produced by changed code that have consumers in other repos
    for c in imp.changed:
        eps = ctx.db.query("SELECT dst FROM edges WHERE src = ? AND kind IN ('EXPOSES','DEFINES')", (c["id"],))
        for e in eps:
            consumers = ctx.db.query(
                "SELECT s.repo, s.qualname, s.path, s.start_line FROM edges x JOIN nodes s ON s.id = x.src "
                "WHERE x.dst = ? AND x.kind = 'CALLS_REMOTE' AND s.repo != ?", (e["dst"], ctx.repo_name))
            if consumers:
                ep = e["dst"].split(":", 1)[1]
                out.append(Finding(skill=skill, severity="major", category="contract/cross-repo-consumers",
                                   title=f"Endpoint `{ep}` berubah dan dipakai repo lain",
                                   body="Consumer: " + ", ".join(f"{x['qualname']} ({x['repo']}/{x['path']})" for x in consumers[:8]),
                                   path=c["path"], line=c["start_line"],
                                   evidence="; ".join(f"{x['repo']}/{x['path']}:{x['start_line']}" for x in consumers[:8]),
                                   why="Perubahan respons/parameter bisa merusak service lain yang tidak ikut diubah (breaking change).",
                                   suggestion="Pastikan kompatibel mundur (tambah field, jangan ubah/hapus), atau koordinasikan rilis dengan pemilik consumer.",
                                   confidence=0.65, meta={"heuristic": True, "endpoint": ep}))
    # contract files: removed operations / paths
    for fd in ctx.diffs:
        if not re.search(r"(openapi|swagger|asyncapi).*\.(ya?ml|json)$|\.proto$|\.graphql$", fd.path, re.I):
            continue
        for ln, text in sorted(fd.removed.items()):
            if re.match(r"^\s{0,4}/[\w{}/.-]*:\s*$", text) or re.match(r"^\s*rpc\s+\w+", text) or re.match(r"^\s+(get|post|put|patch|delete):\s*$", text):
                out.append(Finding(skill=skill, severity="major", category="contract/removed-operation",
                                   title="Operasi dihapus dari file kontrak", path=fd.path, line=None,
                                   evidence=f"{fd.path} (baris lama {ln}): -{text.strip()}",
                                   why="Consumer yang mengikuti kontrak lama akan gagal.",
                                   suggestion="Tandai deprecated dulu dan beri masa transisi.", confidence=0.7,
                                   meta={"heuristic": True}))
    return out


# ---------------------------------------------------------------------------
# test-coverage
# ---------------------------------------------------------------------------
TEST_RX = re.compile(r"(^|/)(tests?|__tests__|spec)/|_test\.(go|py)$|\.test\.[jt]sx?$|\.spec\.[jt]sx?$|Test\.java$|(^|/)test_[^/]+\.py$")


def test_coverage(ctx, skill: str) -> list[Finding]:
    src = [fd for fd in ctx.diffs if language_for(fd.path) and not TEST_RX.search(fd.path) and fd.status != "deleted"]
    tests = [fd for fd in ctx.diffs if TEST_RX.search(fd.path)]
    if not src or tests:
        return []
    changed = [c for c in (ctx.impact.changed if ctx.impact else []) if c["kind"] in ("function", "method")]
    untested = []
    for c in changed[:20]:
        hits = ctx.db.one("SELECT COUNT(*) c FROM refs WHERE name = ? AND kind = 'call' AND repo = ? AND "
                          "(path LIKE '%test%' OR path LIKE '%spec%')", (c["name"], ctx.repo_name))["c"]
        if not hits:
            untested.append(c)
    if not untested:
        return []
    names = ", ".join(f"`{c['qualname']}`" for c in untested[:6])
    first = untested[0]
    return [Finding(skill=skill, severity="minor", category="tests/missing",
                    title="Perubahan logika tanpa test yang ikut berubah",
                    body=f"Fungsi yang berubah dan tidak terlihat dipanggil dari test mana pun: {names}.",
                    path=first["path"], line=first["start_line"],
                    evidence=f"{len(src)} file sumber berubah, 0 file test berubah; tidak ada referensi test ke {names}",
                    why="Tanpa test, regresi pada perubahan ini sulit tertangkap.",
                    suggestion="Tambahkan test untuk jalur utama dan kasus batas.", confidence=0.6,
                    meta={"heuristic": True})]


# ---------------------------------------------------------------------------
# performance
# ---------------------------------------------------------------------------
LOOP_RX = re.compile(r"^\s*(for\s+.+\s+in\s+|for\s*\(|\.forEach\(|\.map\(\s*(async\s*)?\(|while\s)")
QUERY_RX = re.compile(r"\.(query|execute|filter|get|find|findOne|findById|fetch|select)\s*\(|await\s+fetch\(|requests\.(get|post)\(")


def performance(ctx, skill: str) -> list[Finding]:
    out = []
    for fd in ctx.diffs:
        if not fd.path.endswith(CODE_EXT):
            continue
        lines = sorted(fd.added.items())
        for i, (ln, text) in enumerate(lines):
            if LOOP_RX.search(text):
                for ln2, t2 in lines[i + 1:i + 5]:
                    if ln2 - ln > 5:
                        break
                    if QUERY_RX.search(t2):
                        out.append(_f(skill, "minor", "performance/n-plus-one", "Query atau HTTP call di dalam loop (N+1 query)",
                                      fd, ln2, t2, "Jumlah query naik sebanding jumlah item; respons melambat saat data besar.",
                                      "Ambil data sekaligus (batch / eager loading / IN (...)).", 0.55))
                        break
    return out


# ---------------------------------------------------------------------------
# impact-analysis
# ---------------------------------------------------------------------------

def impact_analysis(ctx, skill: str) -> list[Finding]:
    imp = ctx.impact
    if not imp:
        return []
    out = []
    cross = imp.cross_repo_consumers()
    if cross:
        repos = sorted({a.repo for a in cross if a.repo})
        first = imp.changed[0] if imp.changed else {"path": None, "start_line": None}
        out.append(Finding(skill=skill, severity="info", category="impact/cross-repo",
                           title=f"Perubahan menjangkau {len(repos)} repo lain: {', '.join(repos)}",
                           body="; ".join(f"{a.name} ({a.repo}/{a.path}, via {a.via})" for a in cross[:10]),
                           path=first["path"], line=first["start_line"],
                           evidence="; ".join(f"{a.repo}/{a.path}:{a.line}" for a in cross[:10]),
                           why="Reviewer perlu memastikan consumer di repo lain tetap berjalan.",
                           suggestion="Cek kompatibilitas dan, jika perlu, minta review dari pemilik repo tersebut.",
                           confidence=0.8, meta={"heuristic": True}))
    if imp.affected_count >= 30:
        out.append(Finding(skill=skill, severity="info", category="impact/large-radius",
                           title=f"Radius dampak besar: {imp.affected_count} simbol terdampak",
                           evidence=f"{imp.affected_count} node terdampak dalam {len(imp.repos)} repo",
                           why="Perubahan dengan fan-in besar berisiko regresi di banyak tempat.",
                           suggestion="Pertimbangkan memecah PR atau menambah test integrasi.", confidence=0.7,
                           meta={"heuristic": True}))
    return out


# ---------------------------------------------------------------------------
# business-context: questions instead of assertions when evidence is weak
# ---------------------------------------------------------------------------

def business_context(ctx, skill: str) -> list[Finding]:
    from ..knowledge import sidecar
    from ..knowledge.business import assumption_confidence, load_business

    out = []
    biz = load_business(ctx.ws)
    threshold = float(ctx.ws.get("thresholds.business_confidence", 0.7))
    doc_hit = any(s.kind in ("doc", "issue", "mcp") for s in ctx.sources)
    for cid in ctx.capabilities:
        cap = biz.capability(cid)
        meta = sidecar.load_meta(ctx.ws, cid)
        verified = any(r.get("status") == "verified" for r in meta["requirements"].values())
        conf = assumption_confidence(has_verified_spec=verified, has_business_entry=bool(cap),
                                     has_docs=doc_hit, name_only=not cap)
        if cap and cap.critical:
            out.append(Finding(skill=skill, severity="info", category="business/critical-capability",
                               title=f"Menyentuh capability kritis: {cap.name}",
                               evidence=f"file di PR cocok dengan paths capability '{cid}' di business.yaml",
                               why=(cap.description or "") + (f" Revenue: {cap.revenue}." if cap.revenue else ""),
                               suggestion="Uji journey: " + ", ".join(cap.journeys) if cap.journeys else
                               "Pastikan journey utama capability ini diuji.", confidence=0.85, meta={"heuristic": True}))
        if conf < threshold and not ctx.pr_changes:
            name = cap.name if cap else cid
            ctx.questions.append(Question(
                text=f"PR ini mengubah perilaku capability **{name}**. Apa aturan bisnis yang diharapkan setelah perubahan ini?",
                options=["Perilaku tidak berubah (refactor)", "Aturan baru (mohon jelaskan singkat)", "Belum diputuskan"],
                capability=cid, reason=f"confidence asumsi bisnis {conf} < {threshold}; belum ada spec verified",
                confidence=conf))
    if not (ctx.meta.get("body") or "").strip() and ctx.target.kind == "github":
        out.append(Finding(skill=skill, severity="nit", category="process/empty-description",
                           title="Deskripsi PR kosong", evidence="body PR kosong",
                           why="Reviewer kehilangan konteks 'kenapa' perubahan ini dibuat.",
                           suggestion="Tambahkan tujuan, link tiket, dan cara menguji.", confidence=0.9,
                           meta={"heuristic": True}))
    return out


HEURISTICS = {
    "security-review": security_review,
    "db-migration-review": db_migration_review,
    "api-contract-review": api_contract_review,
    "test-coverage": test_coverage,
    "performance": performance,
    "impact-analysis": impact_analysis,
    "business-context": business_context,
}
