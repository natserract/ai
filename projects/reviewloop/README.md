# ReviewLoop

ReviewLoop adalah agen review PR yang makin pintar di setiap scan. Ia membangun **code graph lintas repo** untuk melihat dampak perubahan, menyimpan pemahamannya sebagai **spec (OpenSpec)**, menarik konteks dari GitHub, Slack, dokumen, dan server MCP, lalu menulis review dalam **bahasa ibu Anda**. Tidak ada yang keluar dari mesin Anda tanpa **persetujuan manusia**.

Implementasi ini mengikuti RFC *Smart Learning Loop untuk PR Review*.

```
PR masuk → ingest → code graph (inkremental) → peta dampak → konteks L0–L3 (compaction)
→ skill sub-agent (impact, security, kontrak, migrasi, test, performa, bisnis) → security (CVE + reachability)
→ gerbang akurasi (bukti wajib, memori false positive, critic, kalibrasi) → pertanyaan klarifikasi
→ draft OpenSpec change + draft glossary → TL;DR → laporan → APPROVAL QUEUE → GitHub / Slack / dokumen lokal
                         ↑                                                              │
                         └──── knowledge store (spec, fakta, glossary, lessons) ◄── feedback
```

---

## Mulai cepat (demo, tanpa API key)

```bash
pip install -e ".[all]"
python examples/make_demo.py /tmp/rl-demo          # 2 repo: payments-service (Python) + checkout-web (TS)
cd /tmp/rl-demo
reviewloop init                                    # .reviewloop/ + openspec/ + 17 istilah glossary awal
reviewloop index --dossiers
reviewloop scan --repo payments --base main --head feature/voucher-cap --offline
reviewloop dashboard                               # http://127.0.0.1:8765
```

PR demo sengaja berisiko. Scan offline (heuristik saja) menemukan:

- `legacy_discount` dihapus padahal masih dipanggil `checkout()` (**blocker**)
- respons `GET /api/vouchers/{code}` berubah dan dipakai `fetchVoucher` di repo **checkout-web** (lintas repo)
- SQL injection via f-string, token user ditulis ke log
- migrasi `DROP COLUMN` dan `NOT NULL` tanpa `DEFAULT`, beserta siapa yang membaca tabelnya
- paket `requets` (typosquatting dari `requests`)
- fungsi yang berubah tanpa test, query di dalam loop (N+1)

Laporan lengkap ada di `.reviewloop/reports/`. Isinya: diagram Mermaid, capability bisnis yang tersentuh, istilah glossary, dan checklist reviewer.

Dengan provider LLM (mis. `ANTHROPIC_API_KEY` atau `GEMINI_API_KEY` di-set, tanpa `--offline`), setiap skill juga berjalan sebagai sub-agent LLM yang menavigasi graph lewat tool. Mode ini juga menghasilkan TL;DR naratif, pertanyaan klarifikasi, dan draft requirement OpenSpec.

---

## Pemetaan ke RFC

| RFC | Implementasi | Modul |
| --- | --- | --- |
| 1. Code graph: dipakai di mana, untuk apa | tree-sitter (Python, JS, TS/TSX, Go, Java), simbol + call/import, route HTTP, HTTP client, event pub/sub, tabel SQL, feature flag, gRPC. Kontrak OpenAPI/proto/AsyncAPI/GraphQL. CODEOWNERS. Ringkasan tujuan per simbol di-cache per hash. Index inkremental | `graph/` |
| Lintas repo | Node resource (endpoint, topic, tabel) dipakai bersama oleh semua repo. Route di repo A dan client di repo B bertemu di node yang sama | `graph/indexer.py` |
| Analisis dampak | diff → simbol berubah → reverse BFS N hop (producer → resource → consumer), simbol yang dihapus tapi masih dipanggil, Mermaid + graph interaktif | `graph/impact.py` |
| 2. Hasil analisis jadi spec | OpenSpec (`openspec/specs`, `openspec/changes`, delta ADDED/MODIFIED/REMOVED) + sidecar `.reviewloop/meta/<cap>.yaml` (status draft/verified/needs-review, confidence, sumber, `code_refs` untuk deteksi basi). Agen hanya membuat *change*; archive hanya lewat approval | `knowledge/openspec.py`, `knowledge/sidecar.py` |
| 3. Konteks multi-sumber + compaction | GitHub (PR, komentar, review, issue terkait, commit), Slack (channel allowlist), dokumen lokal (BM25), server MCP apa pun. Konteks berlapis L0–L4, budget token per slot, distilasi thread, sitasi `[S#]`, isolasi sub-agent, prompt caching | `sources/`, `context/` |
| Strategi konteks skala besar | Peta sistem L0 (cached prefix), feature dossier, navigasi agentic (`who_calls`, `callees`, `find_contract`, `read_symbol`, `get_spec`, `search`), kontrak sebagai batas antar repo, catatan konteks per scan untuk mengukur retrieval recall | `knowledge/dossier.py`, `skills/runner.py` |
| 4. Model bisnis + struktur organisasi | `business.yaml` (capability, critical, journey, revenue, compliance) dan `org.yaml` (orang, peran, tim, RACI). Skor confidence asumsi. Di bawah ambang → pertanyaan, maksimal 3 per PR, dirutekan ke author. Pertanyaan ke peran senior atau tim lain → approval ketat. Jawaban → fakta verified, tidak ditanyakan lagi | `knowledge/business.py`, `review/questions.py` |
| 5. Review akurat dan menjelaskan | Struktur laporan tetap. Bukti wajib, critic pass, memori false positive, kalibrasi per kategori, batas jumlah temuan | `review/` |
| 6. Human approval | Approval queue dengan tier `strict` dan `loosenable`. Edit sebelum publish. Audit log append-only (dijaga trigger DB). Tidak ada aksi approve/merge PR | `approval/` |
| 7. Multiple skills | `SKILL.md` (front-matter + instruksi), router berbasis fitur diff, skill tim di `.reviewloop/skills/` | `skills/` |
| Multibahasa | `language` dan `comment_language` terpisah. Label laporan id/en, prosa LLM mengikuti kode bahasa apa pun. Istilah dengan `translate: false` tidak diterjemahkan | `review/report.py` |
| Security & CVE | Secret di diff, SAST heuristik (OWASP), OSV.dev + reachability dari graph + EPSS + CISA KEV, supply chain (dependency baru, typosquatting, versi tidak dipin), semgrep/gitleaks/trivy bila terpasang | `security/scan.py`, `skills/heuristics.py` |
| Glossary edukatif | Entri Markdown + front-matter. Disebut di laporan ("Istilah di PR ini", link pada kemunculan pertama). Personalisasi "sudah paham". Draft otomatis → verify → publish dengan leak check. Situs statis publik | `knowledge/glossary.py`, `publicsite/` |
| Harness yang memperbaiki diri | Replay set (train/heldout) → propose (dari FP, feedback, miss) → probe → compose (F1 naik, recall per kategori tidak turun, dicek di heldout) → lesson `proposed` → approval → `harness.yaml` | `learning/` |
| Output | Dokumen lokal (MD + HTML + JSON), sticky GitHub comment, inline review comment, DM/komentar pertanyaan, dashboard lokal | `review/report.py`, `dashboard/` |
| Metrik | acceptance, FP rate, recall/precision/retrieval replay, coverage spec kritis, tingkat jawaban pertanyaan, aksi tanpa approval, latensi p50, token/biaya per PR, glossary | `learning/metrics.py` |

---

## Instalasi

Kebutuhan: Python ≥ 3.11 dan `git`.

```bash
pip install -e ".[all]"        # core + anthropic SDK + mcp + pytest
# atau minimal:  pip install -e .   (tanpa Claude/MCP)
```

Variabel lingkungan, di-export atau ditulis di `~/.reviewloop/.env` (salin dari `.env.example`). Variabel yang sudah di-export lebih diutamakan. File `.env` di folder proyek tidak dibaca.

| Variabel | Fungsi |
| --- | --- |
| `ANTHROPIC_API_KEY` | Provider Claude (default) |
| `GEMINI_API_KEY` (atau `GOOGLE_API_KEY`) | Provider Gemini (`llm.provider: gemini`) |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | Provider OpenAI-compatible (`llm.provider: openai`, `llm.model` wajib diisi), termasuk OpenRouter/Ollama/vLLM |
| `GITHUB_TOKEN` | Membaca PR privat dan memposting komentar yang sudah disetujui |
| `SLACK_TOKEN` | Membaca channel allowlist dan mengirim pertanyaan yang sudah disetujui |
| `GITHUB_WEBHOOK_SECRET` | Memverifikasi webhook di `/webhook/github` |
| `RL_HOME` | Lokasi DB SQLite + cache (default `~/.reviewloop`) |
| `RL_USER` | Identitas approver/reviewer (default `$USER`) |
| `RL_OFFLINE=1` | Paksa provider offline (heuristik) |

Cukup satu provider LLM. Pilih di `.reviewloop/config.yaml`:

```yaml
llm:
  provider: gemini         # anthropic (default) | gemini | openai | offline
  # model / fast_model kosong = default provider. Hapus atau ganti nama model Claude yang lama saat pindah provider.
```

Tanpa token GitHub atau Slack, aksi yang disetujui ditulis ke `.reviewloop/outbox/`, tidak dikirim.

---

## Penggunaan

### Workspace dan multi-repo

```bash
reviewloop init          # di folder knowledge tim, atau di root satu repo
```

Isi `.reviewloop/config.yaml`:

```yaml
language: id
comment_language: en          # mis. komentar GitHub berbahasa Inggris, laporan lokal berbahasa Indonesia
repos:
  - {name: payments,     path: ../payments-service, github: acme/payments-service}
  - {name: checkout-web, path: ../checkout-web,     github: acme/checkout-web}
```

Lalu lengkapi `business.yaml` dan `org.yaml`. File template sudah berisi contoh yang dikomentari.

### Scan

```bash
reviewloop scan --repo acme/payments-service --pr 482        # PR GitHub (clone lokal dipakai untuk kode head)
reviewloop scan --repo payments --base main --head my-branch   # range commit lokal
reviewloop scan --repo payments --patch change.diff            # file patch
reviewloop impact --repo payments --base main --mermaid        # peta dampak saja
```

Mode PR mengambil `refs/pull/<n>/head` ke clone lokal dan menganalisisnya di **worktree sementara**, jadi checkout Anda tidak tersentuh.

### Approval

```bash
reviewloop queue                         # strict dulu, lalu loosenable
reviewloop show 12
reviewloop approve 12 --edit body.md     # editan dicatat sebagai sinyal belajar
reviewloop reject 13 --reason "print ini hanya di mode debug"
```

Atau lewat dashboard: **Approval** → edit teks → *Setujui & kirim* / *Tolak*.

Tier aksi:

| Aksi | Tier | Bisa otomatis? |
| --- | --- | --- |
| Summary comment (sticky, diperbarui di setiap push) | loosenable | Ya, jika `approval.auto.summary_comment` dan acceptance ≥ 0.7 dengan ≥ 10 sampel |
| Inline comment minor / nit | loosenable | Ya, per flag |
| Inline comment blocker / major | strict | Tidak |
| Pertanyaan ke author | loosenable | Ya, per flag |
| Pertanyaan ke peran senior / tim lain | strict | Tidak |
| Archive OpenSpec change, verifikasi spec | strict | Tidak |
| Verifikasi / publikasi glossary | strict | Tidak |
| Adopsi lesson harness | strict | Tidak |
| Approve / merge PR | — | Tidak ada aksinya |

### Feedback dan pertanyaan

```bash
reviewloop feedback 57 dismissed --reason "pola ini sengaja"   # 2x di folder yang sama → disembunyikan otomatis
reviewloop sync-feedback 3                                     # reaksi 👍/👎 dan balasan di GitHub → feedback
reviewloop answer 4 "Ya, cap berlaku untuk semua merchant"     # → fakta verified di capability
```

### Spec (OpenSpec)

```bash
reviewloop spec list      # requirement + status sidecar
reviewloop spec stale     # requirement verified yang kodenya berubah → needs-review
```

Jika PR membawa `openspec/changes/<id>/` dari author, change itu menjadi konteks prioritas tertinggi ("niat author"). Requirement-nya dicatat sebagai draft dan bisa diverifikasi lewat aksi `spec_verify`. Jika tidak ada, skill `spec-writer` menulis draft change. Aksi archive hanya muncul jika draft berisi requirement.

### Glossary

```bash
reviewloop glossary list
reviewloop glossary understood idempotency race-condition    # tidak ditonjolkan lagi untuk Anda
reviewloop glossary publish merchant-cap                     # → aksi glossary_publish (leak check saat approve)
reviewloop glossary build-site ./glossary-site               # situs statis: hanya public + verified + lolos leak check
```

Set `glossary.public_base_url` agar GitHub comment menautkan entri publik.

### Belajar dari histori (Propose–Probe–Compose)

1. Isi `.reviewloop/replay/*.yaml` dengan PR lama yang hasilnya sudah diketahui. Formatnya ada di `replay/README.md`.
2. Jalankan:

```bash
reviewloop replay run                 # recall, precision, retrieval recall, recall per kategori
reviewloop harness propose            # usulan dari FP, feedback, dan miss
reviewloop harness improve            # probe train → compose → cek heldout → lesson + aksi adopt_lesson
reviewloop approve <id>               # baru setelah ini harness.yaml berubah
```

### Dashboard dan webhook

```bash
reviewloop dashboard --port 8765
```

Halaman yang tersedia: Ringkasan, Approval, Aktivitas (audit log), Pertanyaan, Knowledge (spec, change, fakta, bisnis, org, dossier), Glossary, Security, Harness, Metrik. Halaman detail scan berisi graph dampak interaktif (Cytoscape), laporan, dan tombol feedback per temuan. Semua POST dilindungi token CSRF per proses.

Untuk scan otomatis, arahkan webhook GitHub (event *Pull requests*) ke `http://<host>:8765/webhook/github` dengan `GITHUB_WEBHOOK_SECRET`, mis. lewat tunnel. Hasilnya tetap masuk approval queue.

### MCP (Jira, Linear, Notion, Confluence, …)

```yaml
sources:
  mcp:
    - name: linear
      command: npx
      args: ["-y", "<paket-mcp-server-linear>"]
      env: {LINEAR_API_KEY: "${LINEAR_API_KEY}"}
      tools:
        - {tool: search_issues, args: {query: "{query}"}}
```

`{query}` diisi dari judul PR, simbol yang berubah, dan nama capability.

### Skill tim

Buat `.reviewloop/skills/<nama>/SKILL.md`:

```markdown
---
name: money-handling
description: Aturan nilai uang
kind: findings
agentic: true
triggers:
  content: ["\\bfloat\\(", "amount"]
severity_floor: minor
---
Nilai uang wajib Decimal. Pembulatan hanya di boundary (tampilan, pembayaran).
```

Skill dengan nama yang sama menimpa skill bawaan. Skill bisa dinonaktifkan lewat `harness.yaml` (`skills.<nama>.disabled: true`).

---

## Keamanan dan privasi

- **Local-first.** Graph, scan, dan feedback ada di SQLite (`$RL_HOME`). Spec, glossary, lesson, dan model bisnis/org ada di git Anda.
- **Redaksi.** Secret dan PII (email, nomor HP Indonesia, NIK, nomor kartu ber-Luhn) disamarkan sebelum teks dikirim ke LLM.
- **Prompt injection.** Teks dari PR, komentar, kode, Slack, dokumen, dan MCP dibungkus `<untrusted>`, dan system prompt menolak instruksi di dalamnya. Semua aksi keluar tetap lewat approval.
- **Least privilege.** GitHub hanya butuh izin baca contents dan tulis pull requests. Slack hanya membaca channel di allowlist.
- **Retensi.** Teks sumber disimpan `retention_days` (default 30) lalu dihapus otomatis.
- **Audit log append-only.** Update dan delete ditolak oleh trigger SQLite.

---

## Keterbatasan yang perlu diketahui

- **Resolusi call bersifat heuristik.** Prioritas resolusi: file yang sama, lalu file yang di-import, lalu repo yang sama. Nama yang ambigu lintas repo sengaja tidak dihubungkan. Dynamic dispatch, reflection, dan routing berbasis konfigurasi bisa terlewat. Untuk referensi presisi, indexer SCIP bisa ditambahkan di `graph/` (belum dibuat).
- **Graph mencerminkan state scan terakhir.** Scan PR mengindeks kode head PR. `reviewloop index` mengembalikannya ke branch yang ter-checkout. Index dilakukan per hash file, jadi bolak-balik antar keduanya tetap murah.
- **Retrieval dokumen memakai BM25.** Hook embedding tersedia (`context/retrieval.hybrid_search`) tapi belum disambungkan ke provider embedding.
- **Mode offline tidak menulis requirement OpenSpec, TL;DR naratif, atau pertanyaan dari LLM.** Temuan deterministik, dampak, dan laporan tetap lengkap.
- **CVE butuh akses ke `api.osv.dev`, `api.first.org`, dan `cisa.gov`.** Jika diblokir, laporan menulis "tidak tersedia", bukan "aman".
- **Model default mengikuti provider.** Claude: `claude-sonnet-5-5` dan `claude-haiku-5-5`. Gemini: `gemini-3.8-flash` dan `gemini-3.5-flash-lite`. Provider `openai` tidak punya default. Ganti di `llm.model` / `llm.fast_model`. Biaya per PR hanya terhitung jika `llm.price_per_mtok` diisi.

---

## Pengujian

```bash
pytest -q
```

Saat ini ada 24 test. Yang dicakup:

- parser 4 bahasa
- dampak lintas repo
- semua kategori temuan demo
- alur PR GitHub dengan API tiruan dan `refs/pull/7/head` sungguhan: belum ada yang terkirim sebelum approval, sticky comment diperbarui (bukan diduplikasi), reaksi 👎 menjadi feedback
- memori false positive
- pertanyaan → fakta → tidak ditanyakan ulang
- personalisasi glossary, leak check, dan situs publik
- OpenSpec archive lewat approval
- replay + Propose–Probe–Compose sampai adopsi lesson
- loop tool-use Claude dengan SDK tiruan
- sumber MCP terhadap server MCP stdio sungguhan
- CSRF dashboard dan signature webhook

## Struktur

```
reviewloop/
  cli.py  config.py  db.py  scaffold.py
  graph/       parser, indexer, contracts, manifests, impact, query, summaries
  knowledge/   openspec, sidecar, business, glossary, lessons, dossier (+ peta sistem L0)
  context/     redact, retrieval (BM25), compaction (budget, distilasi), assembler (L0–L4)
  sources/     github, slack, docs, mcp_source
  skills/      base, router, runner (+ tool agentic), heuristics, builtin/*/SKILL.md
  security/    scan (OSV, EPSS, KEV, reachability, supply chain, tool eksternal)
  review/      engine (pipeline), critic, questions, report (i18n), models
  approval/    queue (tier, auto), publishers (GitHub, Slack, outbox, spec, glossary, lesson)
  learning/    feedback, harness (Propose–Probe–Compose), replay, metrics
  dashboard/   FastAPI + Jinja2, webhook
  publicsite/  situs glossary statis
examples/make_demo.py   tests/
```
