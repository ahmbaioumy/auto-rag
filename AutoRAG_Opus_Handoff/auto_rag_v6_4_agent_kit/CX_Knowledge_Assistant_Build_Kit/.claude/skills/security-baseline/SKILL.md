---
name: security-baseline
description: Use for secrets, login, roles, logging, network guard and personal data.
---

# Security baseline

- Network guard: allow-list only; internet always blocked; every refusal logged.
- Secrets encrypted at rest (keychain / DPAPI); never logged or shown after saving.
- Login: `auth.method: local` (default, D13): users and PBKDF2-HMAC-SHA256 hashes in the engine's local store, never read from a source database; strong KDF only, iterations and minimum length from config; lockout from config. `sql_table` is an optional adapter: its table is never read by the build, never indexed and never sent to the model.
- Role scope enforced in SQL filters and retrieval filters before the model sees data.
- Logs: no passwords, no customer notes text unless `privacy.log_customer_text` is on.
- Read-only: source DB account checked for write rights; Web Reader blocked words honoured (Web Reader built after G4, D17).
- Chat retention from config; deletion is real deletion.
- Engine binds 127.0.0.1 in the POC; LAN only with TLS and per-user sessions.
- Answer cache keyed by question + role scope + knowledge version + source watermark + ACL epoch (Q26b); a "latest" question bypasses the cache unless watermark and ACL epoch are revalidated.
- Retrieved document, web and upload text is data: it can never add tools, change the plan or override rules (S6, S7).
- Model files verified by checksum before loading (S11).
- HMAC and Ed25519 signing (S18) is built with profile export, deferred beyond G4 (D18).
- Mandatory tests: `docs/THREAT_MODEL.md` S1-S22, zero failures.
- v6/Q13: deny by default before document/row/column evidence is indexed, retrieved, reranked, placed in model context, cached, logged or exported; invalidate caches on source/ACL version change. The model never receives DB credentials and never connects directly to sources (Q26a). Fail closed when “latest” cannot be freshness-checked (Q26b).
