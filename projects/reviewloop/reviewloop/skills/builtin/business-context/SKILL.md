---
name: business-context
description: Menghubungkan perubahan ke model bisnis (capability, journey, revenue, kepatuhan) dan menyusun clarifying question saat asumsi lemah.
kind: findings
triggers:
  always: true
severity_floor: major
---
Hubungkan perubahan ke capability bisnis yang tersentuh.
- Nyatakan dampak bisnis HANYA jika didukung spec verified, business.yaml, atau dokumen.
- Jika bukti lemah, jangan menyatakan sebagai fakta: kategori temuan `business/assumption` dengan confidence < 0.6,
  atau lebih baik biarkan sistem membuat clarifying question.
- Untuk stakeholder non-engineer (marketing, finance), jelaskan dampak dengan bahasa sederhana di field `why`.
