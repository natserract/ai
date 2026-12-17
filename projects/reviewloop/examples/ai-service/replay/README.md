# Replay set

Kumpulkan 30–50 PR lama yang kemudian di-revert atau diikuti hotfix. Satu file YAML per kasus:

```yaml
id: voucher-race
repo: payments
base: 1a2b3c4      # commit sebelum PR
head: 5d6e7f8      # commit PR
split: train       # train | heldout
expected:
  - {category: "security/sql-injection", path: "app/vouchers.py"}
forbidden:
  - {category: "tests/missing"}
relevant_files: ["app/vouchers.py"]
```

Jalankan: `reviewloop replay run` dan `reviewloop harness improve`.
