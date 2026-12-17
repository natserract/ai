---
name: performance
description: Pola performa berisiko (N+1 query, call jaringan dalam loop, alokasi besar, query tanpa index/limit).
kind: findings
triggers:
  languages: [python, javascript, typescript, tsx, go, java]
severity_floor: minor
---
Laporkan hanya pola performa yang realistis berdampak pada jalur yang sering dipanggil
(gunakan informasi endpoint/consumer di konteks untuk menilai frekuensi).
