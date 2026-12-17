---
term: Race condition
aliases:
- kondisi balapan
- race
category: teknis
level: lanjut
visibility: public
status: verified
translate: false
related:
- idempotency
references:
- https://cwe.mitre.org/data/definitions/362.html
cwe:
- CWE-362
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: Behaviour that depends on the timing of concurrent operations on shared
  state.
---
**Definisi:** Hasil program bergantung pada urutan waktu beberapa proses yang mengakses data yang sama secara bersamaan.

**Kenapa penting:** Saldo, stok, atau kuota bisa terpakai dua kali.

**Kesalahan umum:** Pola baca-lalu-tulis (read-modify-write) tanpa lock, transaksi, atau update atomik.
