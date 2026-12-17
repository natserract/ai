---
name: security-review
description: Review keamanan logika kode berbasis OWASP Top 10 / ASVS (authz, injection, SSRF, data pribadi, validasi input).
kind: findings
agentic: true
triggers:
  languages: [python, javascript, typescript, tsx, go, java]
---
Periksa perubahan untuk:
- Otorisasi dan kepemilikan data (IDOR): apakah endpoint/fungsi baru memeriksa user boleh mengakses data itu?
- Injection (SQL, command, template, LDAP), SSRF, path traversal, XSS.
- Data pribadi (email, nomor telepon, NIK, kartu) yang masuk ke log, respons, atau pihak ketiga.
- Validasi input dan batas (ukuran, tipe, rentang), termasuk mass assignment.
- Kriptografi dan manajemen secret.

Setiap temuan wajib menyebut baris kode sebagai bukti dan CWE bila relevan.
Bedakan "pasti" dan "mungkin": temuan yang bergantung pada asumsi diberi confidence < 0.6.
