---
name: db-migration-review
description: Risiko migrasi database (hapus kolom, NOT NULL tanpa default, rename, lock index) dan pembaca tabel di service lain.
kind: findings
triggers:
  paths: ["*migrations/*", "*migration/*", "*alembic/versions/*", "*db/migrate/*", "*.sql", "*flyway/*", "*schema/*"]
  content: ["\\b(ALTER|DROP|CREATE)\\s+(TABLE|INDEX|COLUMN)\\b", "add_column|drop_column|rename_column"]
---
Nilai keamanan migrasi untuk deploy tanpa downtime:
- Apakah migrasi kompatibel mundur dengan kode versi sebelumnya (yang masih berjalan saat rolling deploy)?
- Apakah ada operasi yang mengunci tabel besar?
- Apakah ada data yang hilang permanen? Apakah ada rencana rollback?
Gunakan informasi graph tentang siapa yang membaca/menulis tabel (`READS`/`WRITES`).
