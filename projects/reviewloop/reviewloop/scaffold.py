"""`reviewloop init`: create .reviewloop/ and openspec/ with documented templates."""
from __future__ import annotations

from pathlib import Path

from .knowledge.glossary import write_seeds

CONFIG = """# ReviewLoop — konfigurasi workspace
language: id               # bahasa laporan lokal & dashboard (id, en, jv, ...)
comment_language: id       # bahasa GitHub comment; pakai "en" untuk tim lintas negara

llm:
  provider: anthropic      # anthropic | gemini | openai | offline   (offline = heuristik saja, tanpa API key)
  # model: ...             # kosong = default provider; wajib diisi untuk openai
  # fast_model: ...        # model murah untuk ringkasan
  # price_per_mtok: {input: 0.0, output: 0.0}   # isi agar biaya per PR terhitung

# Satu workspace bisa mencakup banyak repo. Kosongkan untuk memakai folder ini sebagai satu-satunya repo.
repos: []
#  - name: payments
#    path: ../payments-service
#    github: acme/payments-service
#  - name: checkout-web
#    path: ../checkout-web
#    github: acme/checkout-web

sources:
  slack:
    enabled: false
    channels: []           # allowlist, mis. ["payments", "eng-checkout"]
  docs:
    paths: [README.md, docs, adr]
  mcp: []                  # server MCP untuk Jira/Linear/Notion, lihat README

approval:
  auto:                    # longgarkan hanya setelah acceptance rate stabil
    summary_comment: false
    inline_minor: false
    inline_nit: false
    author_question: false

glossary:
  public_base_url: ""      # mis. https://acme.github.io/glossary  (situs dari `reviewloop glossary build-site`)
  site_title: Glossary
"""

BUSINESS = """# Model bisnis. Dipakai untuk menghubungkan kode ke capability dan menilai dampak bisnis.
product: ""
description: ""
customers: []
revenue_flows: []
compliance: []            # mis. [PCI DSS, UU PDP No. 27/2022]
capabilities: []
#  - id: checkout
#    name: Checkout & pembayaran
#    description: Alur bayar dari keranjang sampai konfirmasi
#    critical: true
#    revenue: sumber utama pendapatan
#    journeys: [checkout dengan voucher, bayar dengan e-wallet]
#    paths: ["app/checkout/*", "app/payments/*"]
#    repos: [payments]
#    endpoints: ["/api/checkout"]
"""

ORG = """# Struktur organisasi. Dipakai untuk mengarahkan clarifying question dan menjelaskan dampak ke peran non-engineer.
people: []
#  - handle: andi
#    name: Andi
#    role: Engineering Lead
#    team: payments
#    github: andi-gh
#    slack: U0123ABC
#    language: id
teams: []
raci: []
#  - capability: checkout
#    responsible: andi
#    accountable: sari        # mis. Head of Product
#    consulted: [budi]
#    informed: [marketing-lead]
"""

HARNESS = """# Harness review yang bisa dipelajari. Diubah hanya lewat lesson yang disetujui (reviewloop harness ...).
version: 1
global_rules: []
skills: {}
suppress: []
budget: {}
thresholds: {}
"""

SKILL_EXAMPLE = """---
name: team-conventions
description: Konvensi tim (contoh). Hapus atau ubah sesuai kebutuhan.
kind: findings
triggers:
  languages: [python]
severity_floor: minor
---
- Semua akses database lewat repository layer, bukan query langsung di handler.
- Nilai uang memakai Decimal, bukan float.
"""

REPLAY_README = """# Replay set

Kumpulkan 30–50 PR lama yang kemudian di-revert atau diikuti hotfix. Satu file YAML per kasus:

```yaml
id: voucher-race
repo: payments
base: 1a2b3c4      # commit sebelum PR
head: 5d6e7f8      # commit PR
split: train       # train | heldout
expected:
  - {category: "security/sql-injection", path: "app/vouchers.py"}
forbidden:
  - {category: "tests/missing"}
relevant_files: ["app/vouchers.py"]
```

Jalankan: `reviewloop replay run` dan `reviewloop harness improve`.
"""

GITIGNORE = "outbox/\nreports/\n"


def init_workspace(root: Path, *, force: bool = False) -> list[str]:
    rl = root / ".reviewloop"
    created = []
    files = {
        rl / "config.yaml": CONFIG, rl / "business.yaml": BUSINESS, rl / "org.yaml": ORG, rl / "harness.yaml": HARNESS,
        rl / "skills" / "team-conventions" / "SKILL.md.example": SKILL_EXAMPLE, rl / "replay" / "README.md": REPLAY_README,
        rl / ".gitignore": GITIGNORE,
    }
    for p, content in files.items():
        if p.exists() and not force:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        created.append(str(p.relative_to(root)))
    for d in (rl / "meta", rl / "lessons", rl / "dossiers", rl / "glossary", root / "openspec" / "specs",
              root / "openspec" / "changes"):
        d.mkdir(parents=True, exist_ok=True)
    from .config import load_workspace

    n = write_seeds(load_workspace(root))
    if n:
        created.append(f".reviewloop/glossary/ ({n} istilah awal)")
    return created
