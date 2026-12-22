# Auto-RAG Backlog (non-blocking findings, Lean bar 2026-12-21)

Review findings outside the gate-blocking quality bar are tracked here with file:line evidence and do not block gate completion.

| ID | Gate | Finding | Evidence (file:line) | Source | Status |
|---|---|---|---|---|---|
| BL-G3-01 | G3 | Report coverage checks only some cells; `zip(items, statuses)` ignores extra items; expected statuses come from a product helper | `autorag/proofs/g3_proof_lifecycle.py:437-462` | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-02 | G3 | Corrupt-active generation: public reader refusal not exercised; pinned-reader behaviour undocumented | `autorag/proofs/g3_proof_lifecycle.py:559-573`; `PROJECT_HQ/WORK_ORDERS/g3_evidence/rollback.json:2-10` | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-03 | G3 | Import-isolation probe ignores failed imports and installs no offline guard | `autorag/proofs/g3_import_probe.py:16-26`; `autorag/proofs/prove_g3_knowledge.py:211-214` | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-04 | G3 | Source hash is checkout-dependent (CRLF vs LF); `--part all` needs recorded HEAD == current HEAD; changed tests not bound | `autorag/proofs/g3_proof_common.py:138-143`; `autorag/proofs/prove_g3_knowledge.py:334` | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-05 | G3 | Aggregate output dropped the top-level `metrics` object (old consumers of `saved["metrics"]` break) | `autorag/proofs/prove_g3_knowledge.py:346-351` | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-06 | G3 | Narrative reader counts stale vs `crash_inject.json`; T-SQL live-test TLS reset cause unproven (query-time resets fail CI if configured) | `PROJECT_HQ/WORK_ORDERS/G3-EVIDENCE.md:37`; `autorag/tests/test_g3_tsql_parity.py:322-333` | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-07 | G3 | Skills table: config-first asks for configuration-service reads, proofs load YAML directly | `PROJECT_HQ/WORK_ORDERS/run-G3-S6/REPORT.md` (Skills applied table) | S6 audit 1, GPT Sol, run-G3-S6-aud1e | open |
| BL-G3-08 | G3 | Hidden-reference edge reconciliation compares a sorted multiset and only requires truthy hidden_refs; no independent per-edge hidden-reference correspondence | `autorag/proofs/g3_proof_live.py:96-99` | S6 verify, GPT Sol, run-G3-S6-verify | open |
| BL-G3-09 | G3 | Inventory revision records creation time, not the revision the JUnit runs executed on (old JUnit files can be stamped current); extends BL-G3-04 | `autorag/proofs/prove_g3_knowledge.py:388-397,427` | S6 verify, GPT Sol, run-G3-S6-verify | open |
| BL-G5-08 | G5 | Injected `hidden_names_loader` path passes `snapshot=None` to `_source_has_customer_fields` (no production caller) | `autorag/engine/knowledge_refresh.py:653-656` | G5 verify4, agy Neon, run-G5-verify4 | open |
| BL-G8-01 | G8 | G8: settings page, import, restore and reset must use `ConfigService.save()` (the only writer that takes the release lock; `test_only_the_config_service_writes_the_user_settings_file` guards it) | `autorag/engine/config.py` (`save`) | G5 fix15 writers ruling | open |
| BL-G5-09 | G5 | `capture_sql_keyset` makes an unkeyed `wm-h-` hash before publish, which publish re-hashes with HMAC (no stored leak; pre-existing) | `autorag/engine/knowledge_refresh.py:762` | G5 audit round 3 / OWN-21 | open |
