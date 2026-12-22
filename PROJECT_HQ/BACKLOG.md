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
| BL-G3-10 | G3 | Report sanitization uses narrow literal YAML replacements | `autorag/proofs/g3_proof_lifecycle.py:156` | S6 fix4 | open |
| BL-G5-01 | G5 | Schedule validation accepts any five tokens as cron | `autorag/engine/config.py:94-101` (branch g5-build) | G5 review | open |
| BL-G5-02 | G5 | Proof counters partly literal totals, not per-assertion | `autorag/proofs/prove_g5_refresh.py:350-363` (g5-build) | G5 review | open |
| BL-G5-03 | G5 | G4 merge needs coordinated kit restamp (shared MSG-SEM-05, manifest/ZIP) | `WO-G4-QA-plan-v2.md:21,58` | G5 review | open |
| BL-G5-04 | planned-app-shell | Application startup/wake must call the engine entrypoint run_startup_or_wake | `autorag/engine/refresh_scheduler.py` (g5-build) | G5 review | open |
| BL-G5-05 | G5 | Test precision: F10 publish happens after retrieval; F16 accepts any ConnectorSecurityError | `autorag/tests/test_g5_refresh.py:872`; `autorag/proofs/prove_g5_refresh.py:317` (g5-build) | G5 review | open |
| BL-PLAN-G8-01 | planned-G8 | Local thumbs up/down per answer | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-G8-02 | planned-G8 | One fixed plain-English source line per answer | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-G7-01 | planned-G7 | Always-on local timing/failure log | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-G7-02 | planned-G7 | Precision@k + MRR, report-only | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-G7-03 | planned-G7 | Hard latency+quality gate before the reranker can be enabled; confirm reranker size/licence offline | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-G7-04 | planned-G7 | Evidence-position test + ordering setting (best passage first, short list) | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-G7-05 | planned-G7 | Rule-based faithfulness scoring (no LLM judge; RAGAs only optional on Colab, synthetic data) | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-PLAN-POSTG7-01 | planned-post-G7 | Example-based question routing | `REVIEW-rag-paper-2026-12-21.md` | RAG research review 2026-12-21 | open |
| BL-G3-11 | G3 | Revision binding omits core dependencies (knowledge_store.py, knowledge_import.py, knowledge_resolve.py); extends BL-G3-04/09 | `autorag/proofs/g3_proof_common.py:41`; `autorag/proofs/prove_g3_knowledge.py:333` | G3 challenge 3, GPT Astra, run-G3-astra-challenge3 | open |
| BL-G6-01 | post-POC | OCR for image-only PDFs (G6 refuses them truthfully; ocr_enabled=false) | `WO-G6-DOCS-plan-v2.md` | G6/G9 plan v2 stamp | open |
| BL-G6-02 | post-POC | `documents.extract_rules` | `WO-G6-DOCS-plan-v2.md` | G6/G9 plan v2 stamp | open |
| BL-G6-03 | post-POC | LLM-generated contextual prefixes (G6 uses deterministic structural metadata) | `WO-G6-DOCS-plan-v2.md` | G6/G9 plan v2 stamp | open |
| BL-G9-01 | G10 | OD-06 network-share backup replication (pilot PC writable company network folder approved 2026-12-22; real folder tested by a standard user before the pilot; stays OPEN in G10-ENG until then) | `WO-G10-PKG-STAMP.md`; `07_DECISIONS_LOG.md` | Owner decision 2026-12-22 (updates G6/G9 plan v2 stamp) | open |
| BL-G5-06 | G5 | Proof child-ready 10 s wait flakes on a slow PC | `autorag/proofs/prove_g5_refresh.py:479-482` (g5-build) | G5 review | open |
| BL-G9-02 | G9 / S1-N | HOLD-G9-7-NATIVE-CHILD (OPEN, not closed): preventive blocking of the native llama-server child's own network traffic; today detect-then-stop only. Bound to S1-N (AppContainer, job limit 1). | `autorag/engine/model_adapter.py` (build_llama_command); `autorag/tests/test_g9_llama_child.py` | G9 fix round 2, finding 7 | open |
| BL-G3-12 | G3 | `run_finalize` does not require `standard_user` | `autorag/proofs/prove_g3_knowledge.py:464-476` | G3 CI-fix audit, agy Neon, run-G3-cifix-aud1 | open |
| BL-G3-13 | G3 | `"offline": null` in a part raises `AttributeError` (fails closed) | `autorag/proofs/g3_proof_common.py:91-94` | G3 CI-fix audit, agy Neon, run-G3-cifix-aud1 | open |
| BL-G3-14 | G3 | `test_g3_proof` not in CI unittest list | `.github/workflows/g1-ci.yml:37-68` | G3 CI-fix audit, agy Neon, run-G3-cifix-aud1 | open |
| BL-G3-15 | G3 | `test_c3_company_api.py:139-143` skips standard-user check on elevated CI | `autorag/tests/test_c3_company_api.py:139-143` | G3 CI-fix audit, agy Neon, run-G3-cifix-aud1 | open |
| BL-G8-01 | post-POC | Chat uploads / Attach button | `WO-G8-UI-plan-v3.md` (OUT); `ACCESS_CONTRACT.md:145` | top PM, Dr.RAG audit 6 | open |
| BL-G8-02 | post-POC | Charts (bundled Chart.js) | `WO-G8-UI-plan-v3.md` (OUT); `REUSE_MAP.md:28` | top PM, Dr.RAG audit 6 | open |
| BL-G8-03 | post-POC | Full knowledge explorer (POC keeps the read-only summary) | `WO-G8-UI-plan-v3.md` (OUT); `ACCESS_CONTRACT.md:147` | top PM, Dr.RAG audit 6 | open |
| BL-G9-08 | G8/G10 | 5 wrong passwords end the session: note for G8 UI and G10 manual (session-end behaviour; renumbered from duplicate BL-G9-02, HOLD-G9-7-NATIVE-CHILD keeps BL-G9-02) | G9 rulings, top PM 2026-12-22 | top PM | open |
| BL-G4-01 | G4 | Later G4 test ideas after the oracle freeze go to builder tests or this list; no more oracle rounds unless one shows a wrong expected answer | G4 freeze rule, top PM 2026-12-22 | top PM | open |
| BL-G5-07 | G5 | If the "refused after hide: auto re-refresh once" rule is large, ship the admin message "refresh again" only and keep the auto re-refresh here | G5 rulings, top PM 2026-12-22 | top PM | open |
| BL-G5-08 | G5 | Named limits (not blocking): exit items 2, 6, 8 of the G5 limits ruling; free-text documents are a named limit owned by G9 | G5 limits, top PM 2026-12-22 | top PM | open |
| BL-G9-03 | G9 | Named limit in the manual: whoever can change the app's files under the Windows login can get round recovery (swap the hash file); recommend app data under a Windows login ordinary users do not share | G9 round 3 recovery, Dr.RAG audit 16 | top PM | open |
| BL-G9-04 | S-B2 | Named limit until S-B2: a cut-off ledger end, or an old database + ledger pair put back together, is not caught; the vault counter (decisions log line 107) will catch it. Not fixed in round 3 because the counter needs the S-B2 vault part. | `autorag/engine/auth_store.py` (ledger read/verify); `07_DECISIONS_LOG.md:107` | G9 round 3 plan row 15 (Opus ledger cut-off finding) | open |
| BL-G9-05 | G9 | closed 2026-12-22: wrong as written; the probe passed (a, d); probe 2026-12-22 on b5084bb: a) PASS, d) PASS (plain socket), 2 passed in 5.09s, exit 0; it works only via the import-time default-argument binding; evidence scratchpad g9-probe05.md; the binding is made explicit in G9 round 3 row 17. (Was: egress DNS rule blocks every hostname.) | `autorag/engine/egress_guard.py:712-717,773-778`; probe `g9-probe05.md` | top PM, Dr.RAG audit 21 | closed |
| BL-G9-06 | G10 | `BootstrapManager.issue()` raises an unhandled `PermissionError` after the Windows account SID changes (restore on another PC/profile). Not fixed now: the right message and re-issue path belong with restore. G10 closes it as it owns backup/restore. | `autorag/engine/auth_store.py:833` | Opus + Sol G9 fix-2 findings (open) | open |
| BL-G9-07 | S-B | Only the proof with a second Windows account (genuine denial of another account to the data folder). The read-only check of the folder permission list (expected accounts, type, rights) moved to G9 round 3 row 18. Not fixed now: needs a second account and a real vault, which S-B sets up. | `autorag/tests/test_g9_windows_lifecycle.py:3` | Sol G9 fix-2 finding; top PM, Dr.RAG audit 21 | open |
