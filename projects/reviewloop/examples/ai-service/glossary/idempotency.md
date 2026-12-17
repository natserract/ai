---
term: Idempotency
aliases:
- idempoten
- idempotent
category: teknis
level: menengah
visibility: public
status: verified
translate: false
related:
- retry
- race-condition
references:
- https://developer.mozilla.org/en-US/docs/Glossary/Idempotent
owner: reviewloop-seed
last_reviewed: '2026-12-17'
definition_en: An operation that has the same effect no matter how many times it is
  applied.
---
**Definisi:** Operasi yang hasilnya sama walaupun dijalankan berkali-kali.

**Kenapa penting:** Request pembayaran yang dikirim ulang karena timeout bisa menagih pelanggan dua kali jika endpoint-nya tidak idempoten.

**Kesalahan umum:** Hanya mengecek "sudah ada atau belum" tanpa kunci unik, sehingga dua request yang datang bersamaan tetap lolos.
