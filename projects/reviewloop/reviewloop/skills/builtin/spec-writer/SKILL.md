---
name: spec-writer
description: Menyusun draft OpenSpec change (proposal, design, delta spec) dari perubahan PR bila author tidak menyertakannya.
kind: spec
triggers:
  always: true
---
Tulis requirement dalam format OpenSpec: "### Requirement: <nama>" dengan kalimat SHALL/MUST,
dan minimal satu "#### Scenario:" berisi **WHEN** / **THEN**.
Hanya tulis requirement yang bisa disimpulkan dari kode dan diskusi. Jika ragu, tulis di proposal sebagai pertanyaan.
Agen hanya membuat change; manusia yang melakukan archive.
