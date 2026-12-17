---
term: Hardcoded secret
aliases:
- hardcoded credentials
- secret di kode
category: security
level: dasar
visibility: public
status: verified
translate: false
related: []
references:
- https://cwe.mitre.org/data/definitions/798.html
cwe:
- CWE-798
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: Credentials embedded directly in source code.
---
**Definisi:** Kredensial (API key, password, token) ditulis langsung di kode.

**Kenapa penting:** Siapa pun yang bisa membaca repo bisa memakai kredensial itu, dan sulit dirotasi.

**Kesalahan umum:** Menganggap repo privat sudah cukup aman.
