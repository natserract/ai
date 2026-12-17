"""Educational glossary: .reviewloop/glossary/<slug>.md (front-matter + body).

* Mentioned during scans: the first mention of a term in a report links to its entry, and each
  report gets an "Istilah di PR ini" section (max N terms, prioritised by relevance to findings).
* Personalised: reviewers mark terms as understood; those stop being highlighted for them.
* Public vs internal: only `visibility: public` + `status: verified` entries that pass the leak
  check are published to the static site and linked from GitHub comments.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..util import read_front_matter, write_front_matter, slugify, today, now_iso


@dataclass
class Term:
    slug: str
    term: str
    aliases: list[str] = field(default_factory=list)
    category: str = "teknis"       # bisnis | teknis | security | internal
    level: str = "menengah"        # dasar | menengah | lanjut
    visibility: str = "internal"   # public | internal
    status: str = "draft"          # draft | verified
    translate: bool = False
    related: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    cwe: list[str] = field(default_factory=list)
    owner: str = ""
    last_reviewed: str = ""
    definition_en: str = ""
    body: str = ""
    path: Path | None = None

    @property
    def definition(self) -> str:
        m = re.search(r"\*\*(?:Definisi|Definition):\*\*\s*(.+?)(?:\n\n|\Z)", self.body, re.S)
        if m:
            return " ".join(m.group(1).split())
        first = self.body.strip().split("\n\n")[0] if self.body.strip() else ""
        return " ".join(first.split())

    def names(self) -> list[str]:
        return [self.term, *self.aliases]

    def to_meta(self) -> dict:
        meta = {"term": self.term, "aliases": self.aliases, "category": self.category, "level": self.level,
                "visibility": self.visibility, "status": self.status, "translate": self.translate,
                "related": self.related, "references": self.references}
        if self.cwe:
            meta["cwe"] = self.cwe
        if self.owner:
            meta["owner"] = self.owner
        if self.last_reviewed:
            meta["last_reviewed"] = self.last_reviewed
        if self.definition_en:
            meta["definition_en"] = self.definition_en
        return meta


def glossary_dir(ws) -> Path:
    return ws.path("glossary")


def load_terms(ws) -> list[Term]:
    d = glossary_dir(ws)
    out = []
    if not d.exists():
        return out
    for p in sorted(d.glob("*.md")):
        meta, body = read_front_matter(p.read_text(encoding="utf-8"))
        out.append(Term(slug=p.stem, term=meta.get("term", p.stem), aliases=list(meta.get("aliases") or []),
                        category=meta.get("category", "teknis"), level=meta.get("level", "menengah"),
                        visibility=meta.get("visibility", "internal"), status=meta.get("status", "draft"),
                        translate=bool(meta.get("translate", False)), related=list(meta.get("related") or []),
                        references=list(meta.get("references") or []), cwe=[str(c) for c in meta.get("cwe") or []],
                        owner=meta.get("owner", ""), last_reviewed=str(meta.get("last_reviewed", "") or ""),
                        definition_en=meta.get("definition_en", ""), body=body, path=p))
    return out


def get_term(ws, slug: str) -> Term | None:
    return next((t for t in load_terms(ws) if t.slug == slug), None)


def save_term(ws, t: Term) -> Path:
    p = glossary_dir(ws) / f"{t.slug}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(write_front_matter(t.to_meta(), t.body), encoding="utf-8")
    t.path = p
    return p


def _pattern(name: str) -> re.Pattern:
    return re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", re.I)


def find_mentions(terms: list[Term], text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in terms:
        n = 0
        for name in t.names():
            if len(name) < 3:
                continue
            n += len(_pattern(name).findall(text))
        for c in t.cwe:
            n += len(_pattern(c).findall(text))
        if n:
            counts[t.slug] = n
    return counts


def pick_terms_for_report(ws, db, terms: list[Term], *, text_by_weight: list[tuple[str, float]],
                          reviewer: str | None, max_terms: int) -> list[Term]:
    """Rank terms by weighted mentions (findings weigh more than diff text); hide ones the reviewer knows."""
    score: dict[str, float] = {}
    for text, w in text_by_weight:
        for slug, n in find_mentions(terms, text).items():
            score[slug] = score.get(slug, 0) + n * w
    known = understood(db, reviewer) if reviewer else set()
    by_slug = {t.slug: t for t in terms}
    ranked = sorted((s for s in score if s not in known), key=lambda s: -score[s])
    return [by_slug[s] for s in ranked[:max_terms]]


def link_first_mentions(markdown: str, terms: list[Term], url_for) -> str:
    """Link the first plain-text mention of each term (skips code spans/blocks and existing links)."""
    parts = re.split(r"(```.*?```|`[^`]*`|\[[^\]]*\]\([^)]*\)|^#.*$|<[^>\n]+>)", markdown, flags=re.S | re.M)
    linked: set[str] = set()
    for i, part in enumerate(parts):
        if i % 2 == 1:
            continue
        for t in terms:
            if t.slug in linked:
                continue
            url = url_for(t)
            if not url:
                continue
            for name in t.names():
                m = _pattern(name).search(part)
                if m:
                    part = part[:m.start()] + f"[{m.group(0)}]({url})" + part[m.end():]
                    linked.add(t.slug)
                    break
        parts[i] = part
    return "".join(parts)


def public_url(ws, t: Term) -> str | None:
    base = (ws.get("glossary.public_base_url") or "").rstrip("/")
    if not base or t.visibility != "public" or t.status != "verified":
        return None
    return f"{base}/{t.slug}/"


def local_url(t: Term, dashboard_base: str = "http://localhost:8765") -> str:
    return f"{dashboard_base}/glossary/{t.slug}"


# ---------------------------------------------------------------------------
# personalisation
# ---------------------------------------------------------------------------

def understood(db, reviewer: str) -> set[str]:
    return {r["term"] for r in db.query("SELECT term FROM term_progress WHERE reviewer = ? AND understood = 1", (reviewer,))}


def mark_understood(db, reviewer: str, slug: str, value: bool = True) -> None:
    db.execute("INSERT OR REPLACE INTO term_progress (reviewer, term, understood, ts) VALUES (?,?,?,?)",
               (reviewer, slug, 1 if value else 0, now_iso()))


# ---------------------------------------------------------------------------
# candidates + leak check
# ---------------------------------------------------------------------------

CWE_RE = re.compile(r"\bCWE-\d{1,4}\b")
ACRONYM_RE = re.compile(r"\b([A-Z]{2,6})\b")
COMMON_ACRONYMS = {"API", "HTTP", "HTTPS", "JSON", "SQL", "URL", "ID", "UI", "PR", "OK", "TODO", "GET", "POST", "PUT",
                   "DELETE", "PATCH", "CI", "CD", "DB", "AWS", "GCP", "CSS", "HTML", "XML", "YAML", "UUID", "JS", "TS",
                   "THEN", "WHEN", "AND", "SHALL", "MUST", "TBD", "NIK", "CWE", "CVE", "NOT", "NULL", "SELECT", "FROM",
                   "WHERE", "ALTER", "TABLE", "INSERT", "INTO", "UPDATE", "SET", "DROP", "CREATE", "INDEX", "COLUMN",
                   "ADD", "VALUES", "JOIN", "ON", "OR", "IN", "IS", "AS", "BY", "ORDER", "GROUP", "LIMIT", "INT", "TEXT",
                   "PK", "FK", "TLS", "SSL", "JWT", "CORS", "REST", "RPC", "ENV", "OS", "IO", "OK", "FAQ", "EN", "ID"}


def extract_candidates(texts: list[str], terms: list[Term], domain_words: list[str]) -> list[str]:
    known = {n.lower() for t in terms for n in t.names()} | {c.lower() for t in terms for c in t.cwe}
    found: dict[str, int] = {}
    blob = "\n".join(texts)
    for m in CWE_RE.findall(blob):
        if m.lower() not in known:
            found[m] = found.get(m, 0) + 1
    for m in ACRONYM_RE.findall(blob):
        if m not in COMMON_ACRONYMS and m.lower() not in known:
            found[m] = found.get(m, 0) + 1
    for w in domain_words:
        if w and w.lower() not in known and _pattern(w).search(blob):
            found[w] = found.get(w, 0) + 2
    return [k for k, v in sorted(found.items(), key=lambda kv: -kv[1]) if v >= 2][:8]


INTERNAL_HOST = re.compile(r"\b[\w-]+\.(internal|corp|local|lan|intra)\b", re.I)
CODE_FENCE = re.compile(r"```.*?```", re.S)


def leak_check(t: Term, internal_names: set[str]) -> list[str]:
    from ..context.redact import find_sensitive

    issues = []
    text = f"{t.term}\n{t.body}\n{' '.join(t.aliases)}"
    for kind, _ in find_sensitive(text):
        issues.append(f"data sensitif terdeteksi: {kind}")
    if INTERNAL_HOST.search(text):
        issues.append("nama host internal")
    lowered = text.lower()
    for name in internal_names:
        if len(name) >= 5 and re.search(r"(?<![\w-])" + re.escape(name.lower()) + r"(?![\w-])", lowered):
            issues.append(f"nama sistem internal: {name}")
    for block in CODE_FENCE.findall(t.body):
        for name in internal_names:
            if len(name) >= 5 and name in block:
                issues.append(f"potongan kode privat menyebut '{name}'")
    return sorted(set(issues))


def new_draft(term: str, definition: str, *, category: str = "teknis", level: str = "menengah",
              explanation: str = "", source: str = "") -> Term:
    body = f"**Definisi:** {definition.strip()}\n"
    if explanation:
        body += f"\n**Kenapa penting:** {explanation.strip()}\n"
    if source:
        body += f"\n_Sumber kandidat: {source}_\n"
    return Term(slug=slugify(term), term=term, category=category, level=level, visibility="internal",
                status="draft", body=body, last_reviewed=today())


# ---------------------------------------------------------------------------
# seed entries (public, verified) written by `reviewloop init`
# ---------------------------------------------------------------------------

SEEDS: list[dict] = [
    {"term": "Idempotency", "aliases": ["idempoten", "idempotent"], "category": "teknis", "level": "menengah",
     "related": ["retry", "race-condition"], "references": ["https://developer.mozilla.org/en-US/docs/Glossary/Idempotent"],
     "definition_en": "An operation that has the same effect no matter how many times it is applied.",
     "body": "**Definisi:** Operasi yang hasilnya sama walaupun dijalankan berkali-kali.\n\n"
             "**Kenapa penting:** Request pembayaran yang dikirim ulang karena timeout bisa menagih pelanggan dua kali "
             "jika endpoint-nya tidak idempoten.\n\n"
             "**Kesalahan umum:** Hanya mengecek \"sudah ada atau belum\" tanpa kunci unik, sehingga dua request yang "
             "datang bersamaan tetap lolos.\n"},
    {"term": "Race condition", "aliases": ["kondisi balapan", "race"], "category": "teknis", "level": "lanjut",
     "cwe": ["CWE-362"], "related": ["idempotency"], "references": ["https://cwe.mitre.org/data/definitions/362.html"],
     "definition_en": "Behaviour that depends on the timing of concurrent operations on shared state.",
     "body": "**Definisi:** Hasil program bergantung pada urutan waktu beberapa proses yang mengakses data yang sama "
             "secara bersamaan.\n\n**Kenapa penting:** Saldo, stok, atau kuota bisa terpakai dua kali.\n\n"
             "**Kesalahan umum:** Pola baca-lalu-tulis (read-modify-write) tanpa lock, transaksi, atau update atomik.\n"},
    {"term": "SQL injection", "aliases": ["sqli"], "category": "security", "level": "dasar", "cwe": ["CWE-89"],
     "references": ["https://cwe.mitre.org/data/definitions/89.html",
                    "https://owasp.org/www-community/attacks/SQL_Injection"],
     "definition_en": "Untrusted input changes the structure of a SQL query.",
     "body": "**Definisi:** Input dari pengguna ikut mengubah struktur query SQL karena digabung langsung ke string "
             "query.\n\n**Kenapa penting:** Penyerang bisa membaca atau mengubah data yang bukan haknya.\n\n"
             "**Kesalahan umum:** Memakai f-string, `%` atau konkatenasi string untuk menyusun query, bukan parameter "
             "binding.\n"},
    {"term": "SSRF", "aliases": ["server-side request forgery"], "category": "security", "level": "menengah",
     "cwe": ["CWE-918"], "references": ["https://cwe.mitre.org/data/definitions/918.html"],
     "definition_en": "The server can be made to send requests to an attacker-chosen destination.",
     "body": "**Definisi:** Server bisa dipaksa mengirim request ke alamat yang dipilih penyerang, termasuk layanan "
             "internal.\n\n**Kenapa penting:** Membuka akses ke sistem internal dan metadata cloud.\n\n"
             "**Kesalahan umum:** Mengambil URL dari input pengguna tanpa allowlist host.\n"},
    {"term": "XSS", "aliases": ["cross-site scripting"], "category": "security", "level": "dasar", "cwe": ["CWE-79"],
     "references": ["https://cwe.mitre.org/data/definitions/79.html"],
     "definition_en": "Untrusted input is rendered as executable script in a user's browser.",
     "body": "**Definisi:** Input yang tidak tepercaya dirender sebagai script yang berjalan di browser pengguna lain.\n\n"
             "**Kenapa penting:** Sesi atau data pengguna bisa dicuri.\n\n"
             "**Kesalahan umum:** Memakai `innerHTML` atau template tanpa escaping untuk data pengguna.\n"},
    {"term": "IDOR", "aliases": ["insecure direct object reference"], "category": "security", "level": "menengah",
     "cwe": ["CWE-639"], "references": ["https://cwe.mitre.org/data/definitions/639.html"],
     "definition_en": "Access to an object is granted by its identifier without an ownership check.",
     "body": "**Definisi:** Akses ke data diberikan hanya berdasarkan ID di request, tanpa memeriksa apakah data itu "
             "milik pengguna yang meminta.\n\n**Kenapa penting:** Pengguna bisa melihat pesanan atau dokumen orang lain "
             "dengan mengganti angka ID.\n\n**Kesalahan umum:** Mengandalkan ID yang sulit ditebak sebagai pengganti "
             "pengecekan otorisasi.\n"},
    {"term": "Command injection", "aliases": ["os command injection"], "category": "security", "level": "menengah",
     "cwe": ["CWE-78"], "references": ["https://cwe.mitre.org/data/definitions/78.html"],
     "definition_en": "Untrusted input reaches an operating-system shell command.",
     "body": "**Definisi:** Input pengguna ikut dieksekusi sebagai perintah shell sistem operasi.\n\n"
             "**Kenapa penting:** Penyerang bisa menjalankan perintah apa pun di server.\n\n"
             "**Kesalahan umum:** `subprocess` dengan `shell=True` atau `os.system` dengan string gabungan.\n"},
    {"term": "Hardcoded secret", "aliases": ["hardcoded credentials", "secret di kode"], "category": "security",
     "level": "dasar", "cwe": ["CWE-798"], "references": ["https://cwe.mitre.org/data/definitions/798.html"],
     "definition_en": "Credentials embedded directly in source code.",
     "body": "**Definisi:** Kredensial (API key, password, token) ditulis langsung di kode.\n\n"
             "**Kenapa penting:** Siapa pun yang bisa membaca repo bisa memakai kredensial itu, dan sulit dirotasi.\n\n"
             "**Kesalahan umum:** Menganggap repo privat sudah cukup aman.\n"},
    {"term": "CVE", "aliases": ["common vulnerabilities and exposures"], "category": "security", "level": "dasar",
     "references": ["https://www.cve.org/"], "definition_en": "A public identifier for a disclosed vulnerability.",
     "body": "**Definisi:** ID publik untuk kerentanan keamanan yang sudah diungkap, contohnya `CVE-2021-44228`.\n\n"
             "**Kenapa penting:** Memudahkan mencari apakah dependency yang dipakai punya celah yang diketahui.\n"},
    {"term": "EPSS", "aliases": ["exploit prediction scoring system"], "category": "security", "level": "menengah",
     "references": ["https://www.first.org/epss/"],
     "definition_en": "A score estimating the probability a CVE will be exploited.",
     "body": "**Definisi:** Skor peluang sebuah CVE dieksploitasi dalam waktu dekat.\n\n"
             "**Kenapa penting:** Membantu memprioritaskan perbaikan, karena tidak semua CVE sama mendesaknya.\n"},
    {"term": "KEV", "aliases": ["known exploited vulnerabilities"], "category": "security", "level": "menengah",
     "references": ["https://www.cisa.gov/known-exploited-vulnerabilities-catalog"],
     "definition_en": "CISA's catalog of vulnerabilities known to be exploited in the wild.",
     "body": "**Definisi:** Katalog CISA berisi kerentanan yang sudah terbukti dieksploitasi.\n\n"
             "**Kenapa penting:** CVE yang ada di KEV sebaiknya diperbaiki lebih dulu.\n"},
    {"term": "Reachability", "aliases": ["reachable", "terjangkau"], "category": "security", "level": "menengah",
     "related": ["cve"], "definition_en": "Whether vulnerable code is actually used by the application.",
     "body": "**Definisi:** Apakah kode yang rentan di sebuah dependency benar-benar dipakai oleh aplikasi.\n\n"
             "**Kenapa penting:** CVE di fungsi yang tidak pernah dipanggil biasanya lebih rendah prioritasnya.\n"},
    {"term": "N+1 query", "aliases": ["n plus one"], "category": "teknis", "level": "menengah",
     "definition_en": "One query per item in a loop instead of one batched query.",
     "body": "**Definisi:** Kode menjalankan satu query untuk daftar, lalu satu query lagi untuk setiap item di "
             "dalam loop.\n\n**Kenapa penting:** Waktu respons naik seiring jumlah data.\n\n"
             "**Kesalahan umum:** Mengakses relasi ORM di dalam loop tanpa eager loading.\n"},
    {"term": "Breaking change", "aliases": ["perubahan tidak kompatibel"], "category": "teknis", "level": "dasar",
     "related": ["blast-radius"], "definition_en": "A change that breaks existing consumers of an interface.",
     "body": "**Definisi:** Perubahan pada API, event, atau skema yang membuat pemakai lama gagal berfungsi.\n\n"
             "**Kenapa penting:** Service lain di repo berbeda bisa rusak tanpa ada perubahan di repo mereka.\n"},
    {"term": "Blast radius", "aliases": ["peta dampak", "radius dampak"], "category": "teknis", "level": "dasar",
     "definition_en": "Everything that can be affected by a change.",
     "body": "**Definisi:** Semua bagian sistem yang bisa terdampak oleh sebuah perubahan kode.\n\n"
             "**Kenapa penting:** Reviewer tahu bagian mana yang perlu ikut dicek atau dites.\n"},
    {"term": "Feature flag", "aliases": ["feature toggle"], "category": "teknis", "level": "dasar",
     "definition_en": "A runtime switch that turns behaviour on or off without a deploy.",
     "body": "**Definisi:** Saklar konfigurasi untuk menyalakan atau mematikan perilaku tanpa deploy ulang.\n\n"
             "**Kenapa penting:** Perubahan bisa dirilis bertahap dan dimatikan cepat jika bermasalah.\n"},
    {"term": "Typosquatting", "aliases": ["typo-squatting"], "category": "security", "level": "menengah",
     "definition_en": "A malicious package named like a popular one.",
     "body": "**Definisi:** Paket berbahaya yang namanya mirip paket populer, mis. `requets` untuk `requests`.\n\n"
             "**Kenapa penting:** Salah ketik satu huruf bisa memasang malware ke aplikasi.\n"},
]


def write_seeds(ws) -> int:
    n = 0
    for s in SEEDS:
        slug = slugify(s["term"])
        if (glossary_dir(ws) / f"{slug}.md").exists():
            continue
        t = Term(slug=slug, term=s["term"], aliases=s.get("aliases", []), category=s.get("category", "teknis"),
                 level=s.get("level", "menengah"), visibility="public", status="verified", translate=False,
                 related=s.get("related", []), references=s.get("references", []), cwe=s.get("cwe", []),
                 owner="reviewloop-seed", last_reviewed=today(), definition_en=s.get("definition_en", ""),
                 body=s["body"])
        save_term(ws, t)
        n += 1
    return n
