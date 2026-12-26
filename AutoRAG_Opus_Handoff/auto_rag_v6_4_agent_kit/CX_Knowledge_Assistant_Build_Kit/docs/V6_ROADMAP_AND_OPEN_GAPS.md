# v6 roadmap and unresolved proof items

## Ordered implementation slices

1. **Connector shell:** local standard-user launch, loopback browser, simple-English connect/test/build/ask, secret handling; no admin or source write. Prove source/model credential separation. Add Q26b live latest reads, source/ACL watermark validation, no stale cache, and atomic refresh/tombstone/rollback.
2. **SQL read-only inventory:** metadata-only discovery and bounded profiling with PII exclusion and user source scope; use SQLite fixture first, SQL Server dummy fixture only if service is available without installation. No autonomous join publication.
3. **Verified metrics:** stable IDs, grain/types/additivity/units/time semantics; typed AST evaluator; company→pack→global source precedence; Q18 independent vectors. Measure exact parity and false joins.
4. **Local documents:** PDF/XLSX extraction, table provenance, mixed Arabic/English content, local-only artifact preflight and ACLs. Separate document claims from metric calculations.
5. **Refresh and correction:** source-specific watermarks, snapshot reconciliation, deletions/tombstones, reversible DQ overlay, rollback and ACL invalidation.
6. **Unseen industry/model:** retail then unknown pack; pure/pack/model/combined ablations, selective model rebuild, no unsupported concept publication.
7. **Performance and optional modes:** cold/warm model, queueing, 300–700 concurrency experiment only with the actual proposed server deployment and named hardware; LAN/enterprise is separate authorization and threat model.

Each slice may be exposed only after its own acceptance gate; do not claim a feature because its schema or specification is present.

## Required proof matrix

| Experiment | Baseline / negative controls | Evidence required |
| --- | --- | --- |
| Connector/source isolation | Attempt source write; model asks for/receives credentials; expired/denied account | Source hashes unchanged; write fails; model prompt/log contains no secret; denial recorded |
| Join discovery | Existing base/renamed fixtures; false key/inclusion, duplicate/null keys, 1-value columns, 6×/288× fanout, ambiguity | Candidate precision/recall from independent relationship labels; zero unsafe published joins; abstention on ambiguous cases |
| Formula correctness | Existing 26 fixture SQL questions, weighted vs naive percentages, interval SL 64.37 vs 76.06, WAPE examples, closing balances | Reference SQL parity, typed-unit/grain check, 100% zero-divide/stock safeguards; no falsely additive output |
| Pack ablation | Pure deterministic; pack only; model-only proposals; combined; held-out retail | Per-slice accuracy/proof and failure classifications; no goldens in prompt/profile |
| Document RAG | Local files with known spans and a permission-denied control | Recall@k, citation span correctness, table extraction accuracy, zero unauthorized retrieval, no egress |
| Refresh | Add/change/delete source records and files; replay same delta | Correct outputs/tombstones, idempotence, source hashes stable, previous verified version survives failure |
| Model independence | Swap compatible local model and embedding model | Stable knowledge/source IDs; only affected vectors change; deterministic metrics unchanged |
| Security | ACL revoke/cache replay, unauthorized columns/rows/docs, prompt injection, unsafe SQL, path traversal | Denied before retrieval/cache/model/export; safe failure and audit event |
| Offline package | Clean disconnected user profile and missing-artifact test | Zero network attempts at runtime; graceful explicit missing dependency; no admin/system changes |

## Open questions that remain evidence-dependent

* Can a portable Windows/browser launch and SQL Server driver be packaged and use source-company SSO for a standard user without installing a service/driver? Do not promise until proven on policy-controlled Windows.
* Which local model/embedding combinations meet the POC accuracy/resource trade-off on hardware the owner actually approves? No hardware chosen or throughput measured.
* How are company identities and ACL scopes sourced for multiuser use? Single-machine pilot does not prove 300–700 concurrent authorized users.
* Which parser artifacts and model weights can be redistributed under compatible terms? Audit every component and provide an offline acquisition manifest.
* Which explicit global industry definition sources can legally and accurately support which metrics? Keep source register granular; no 70–80% universal coverage claim.
* Is Ossie model interop useful for a versioned internal schema? Implement optional converter only after real cross-tool round-trip fixtures; preserve non-interoperable provenance/ACL fields.
* Which candidate formula expressions in the inherited pack fail dimensional/grain semantics? Existing validator is syntactic/structural, not a typed semantic checker.

No load, concurrency, offline installer, permission or RAG quality experiment is claimed unless captured in `V6_PROOF_RESULTS.md`.
# v6.1 core implementation note (2026-12-13)

This review bundle still contains no Auto-RAG application runtime. Use `V6_1_CORE_ARCHITECTURE_AND_RESEARCH.md`, `V6_1_REUSE_AND_BENCHMARK_MATRIX.md`, and `V6_1_BENCHMARK_RESULTS.md` for the researched connector core and current proof. The executable harness proves only synthetic in-memory SQLite behavior. Next gated work is exact-pin offline LanceDB 0.42.1 + FTS5 hybrid retrieval, SQL Server read-only adapter, document extraction/OCR/chunking, mixed-source authority, model adapter, UI standard-user launch and representative hardware performance. Keep priorities and unresolved capabilities explicit; a harness pass is not a product feature gate pass.

