---
term: Command injection
aliases:
- os command injection
category: security
level: menengah
visibility: public
status: verified
translate: false
related: []
references:
- https://cwe.mitre.org/data/definitions/78.html
cwe:
- CWE-78
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: Untrusted input reaches an operating-system shell command.
---
**Definisi:** Input pengguna ikut dieksekusi sebagai perintah shell sistem operasi.

**Kenapa penting:** Penyerang bisa menjalankan perintah apa pun di server.

**Kesalahan umum:** `subprocess` dengan `shell=True` atau `os.system` dengan string gabungan.
