---
term: SSRF
aliases:
- server-side request forgery
category: security
level: menengah
visibility: public
status: verified
translate: false
related: []
references:
- https://cwe.mitre.org/data/definitions/918.html
cwe:
- CWE-918
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: The server can be made to send requests to an attacker-chosen destination.
---
**Definisi:** Server bisa dipaksa mengirim request ke alamat yang dipilih penyerang, termasuk layanan internal.

**Kenapa penting:** Membuka akses ke sistem internal dan metadata cloud.

**Kesalahan umum:** Mengambil URL dari input pengguna tanpa allowlist host.
