---
name: impact-analysis
description: Menjelaskan apa yang berubah dan ke mana saja dampaknya (lintas file, lintas repo, endpoint, event, tabel).
kind: findings
agentic: true
triggers:
  always: true
severity_floor: major
---
Fokus pada DAMPAK, bukan gaya kode.

1. Pakai ringkasan dampak dan simbol terdampak di konteks. Jika perlu, gunakan tool `who_calls`,
   `find_contract`, dan `read_symbol` untuk memastikan pemakai sebuah simbol/endpoint.
2. Laporkan hanya dampak yang berisiko: perubahan perilaku yang dipakai service lain, perubahan
   respons endpoint, event yang payload-nya berubah, atau tabel yang dibaca pihak lain.
3. Untuk setiap temuan, sebutkan pemakai yang terdampak (repo/path) sebagai bukti.
4. Jangan melaporkan hal yang sudah jelas aman (mis. refactor internal tanpa pemakai luar).
