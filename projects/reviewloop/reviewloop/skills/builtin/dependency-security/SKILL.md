---
name: dependency-security
description: CVE pada dependency (OSV) dengan prioritas reachability + EPSS/KEV, secrets, supply chain, dan tool eksternal (gitleaks, semgrep, trivy).
kind: security
triggers:
  always: true
---
Dijalankan oleh modul security ReviewLoop (deterministik). Tidak memanggil LLM.
