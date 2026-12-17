---
name: test-coverage
description: Apakah perubahan logika disertai test yang relevan.
kind: findings
triggers:
  languages: [python, javascript, typescript, tsx, go, java]
severity_floor: minor
---
Periksa apakah jalur utama dan kasus batas dari perubahan ini diuji. Jika test berubah, nilai apakah
test tersebut benar-benar menguji perilaku baru (bukan hanya disesuaikan agar lulus).
