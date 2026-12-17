---
term: IDOR
aliases:
- insecure direct object reference
category: security
level: menengah
visibility: public
status: verified
translate: false
related: []
references:
- https://cwe.mitre.org/data/definitions/639.html
cwe:
- CWE-639
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: Access to an object is granted by its identifier without an ownership
  check.
---
**Definisi:** Akses ke data diberikan hanya berdasarkan ID di request, tanpa memeriksa apakah data itu milik pengguna yang meminta.

**Kenapa penting:** Pengguna bisa melihat pesanan atau dokumen orang lain dengan mengganti angka ID.

**Kesalahan umum:** Mengandalkan ID yang sulit ditebak sebagai pengganti pengecekan otorisasi.
