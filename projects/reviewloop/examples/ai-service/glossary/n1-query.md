---
term: N+1 query
aliases:
- n plus one
category: teknis
level: menengah
visibility: public
status: verified
translate: false
related: []
references: []
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: One query per item in a loop instead of one batched query.
---
**Definisi:** Kode menjalankan satu query untuk daftar, lalu satu query lagi untuk setiap item di dalam loop.

**Kenapa penting:** Waktu respons naik seiring jumlah data.

**Kesalahan umum:** Mengakses relasi ORM di dalam loop tanpa eager loading.
