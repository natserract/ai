---
name: api-contract-review
description: Breaking change pada kontrak (endpoint HTTP, gRPC, GraphQL, event) dan simbol publik yang dihapus padahal masih dipakai.
kind: findings
agentic: true
triggers:
  cross_repo: true
  paths: ["*openapi*", "*swagger*", "*asyncapi*", "*.proto", "*.graphql", "*api/*", "*routes*", "*controller*", "*handler*"]
---
Untuk setiap kontrak yang berubah:
1. Apakah perubahan kompatibel mundur? (menambah field opsional = aman; mengubah tipe, mengganti nama,
   menghapus field/endpoint, mengubah status code = breaking).
2. Siapa consumer-nya (gunakan `find_contract` / `who_calls`)? Sebutkan repo dan path.
3. Sarankan strategi: versioning, deprecation, atau koordinasi rilis.
