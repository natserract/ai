---
term: XSS
aliases:
- cross-site scripting
category: security
level: dasar
visibility: public
status: verified
translate: false
related: []
references:
- https://cwe.mitre.org/data/definitions/79.html
cwe:
- CWE-79
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: Untrusted input is rendered as executable script in a user's browser.
---
**Definisi:** Input yang tidak tepercaya dirender sebagai script yang berjalan di browser pengguna lain.

**Kenapa penting:** Sesi atau data pengguna bisa dicuri.

**Kesalahan umum:** Memakai `innerHTML` atau template tanpa escaping untuk data pengguna.
