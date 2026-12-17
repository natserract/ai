---
term: SQL injection
aliases:
- sqli
category: security
level: dasar
visibility: public
status: verified
translate: false
related: []
references:
- https://cwe.mitre.org/data/definitions/89.html
- https://owasp.org/www-community/attacks/SQL_Injection
cwe:
- CWE-89
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: Untrusted input changes the structure of a SQL query.
---
**Definisi:** Input dari pengguna ikut mengubah struktur query SQL karena digabung langsung ke string query.

**Kenapa penting:** Penyerang bisa membaca atau mengubah data yang bukan haknya.

**Kesalahan umum:** Memakai f-string, `%` atau konkatenasi string untuk menyusun query, bukan parameter binding.
