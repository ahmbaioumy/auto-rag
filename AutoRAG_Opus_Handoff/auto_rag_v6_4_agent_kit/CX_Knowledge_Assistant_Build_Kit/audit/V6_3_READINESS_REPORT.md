# Auto-RAG v6.3 implementation-readiness report

**Assessment date:** 2026-12-14  
**Subject:** v6.2 planning/team archive AutoRAG_v6.2_Team_Kit.zip, SHA-256 c9a2ae5e82cc8fbbf4438fba14e5465e44129e754070f35885be57e7a9d80c86.  
**Result type:** evidence review against an independently frozen external checklist, with owner-specific product constraints assessed as a separate overlay. This is not a certification and has no aggregate readiness percentage.

**History note for the v6.4 handoff:** this report is inherited evidence about the v6.2 planning archive. The current Opus entrypoint and gate sequence are the v6.4 G0–G10 guide in `../docs/V6_3_START_HERE.md` (inherited filename); this report does not replace it.

## Finding summary

The v6.2 kit is a useful, internally consistent **planning and synthetic-proof package**, not an implemented desktop Auto-RAG application. Its 18-row module map, G0–G10 gate definitions, product boundary, external benchmark protocols, and synthetic SQL/freshness tests are concrete. In a clean ZIP extraction, the inherited v6.2 validators and fixtures pass. There is no app/runtime source that can connect a user’s model to a live company database or files, so every product-runtime verdict in the ledger is **unverified**.

The frozen external checklist result is **11 artifact-plan passes, 9 partials, 0 fails**; all 20 runtime results are **unverified**. The separate owner overlay has **1 pass, 6 partials, 1 fail**. There is no composite score.

The follow-on [source-level OSS trace](V6_3_UPSTREAM_SOURCE_TRACE.md) now pins and reviews actual WrenAI, Onyx, RAGFlow and AnythingLLM call paths. It adds implementation checks for unconditional SQL read-only enforcement, partial-refresh/delete preservation, ACL before lexical/dense candidate generation, and matched retrieval ablations. This is research and planning evidence only; it does not change the v6.2 runtime verdicts or claim new app behavior. The decision and affected stage guidance are recorded in [ADR-008](../docs/ADR-008-upstream-source-trace-recommendations.md).

One owner-specific Q28 governance control needed correction before using v6.2 to hand work to an implementation worker: its complete-record checker did not require a positive PM worker-authorization record, and the synthetic final example without that field passed. v6.3 adds a separately verifiable PM-authored handoff record and tests negative cases. This explicit record is an adaptation of the owner's staged-review workflow; it is **not attributed to NIST SSDF or any external project**. The checker reports structural record validity only; it neither authenticates a person nor gives permission to change files.

## Verdict rules

- **Artifact verdict** assesses what the v6.2 archive actually documents or executes. **partial** means relevant documentation or a limited synthetic proof exists but important evidence is missing. **fail** marks a demonstrated structural deficiency. It is never a statement about production software.
- **Runtime verdict** is always reported separately. **unverified** means no evidence from the product runtime; it is not a pass or an inference from documentation.
- Severity means remediation order, not likelihood: **critical** blocks safe/credible implementation or handoff; **high** blocks the corresponding gate; **medium** should be closed before adding that optional subsystem.
- Each frozen external check has one machine-readable ledger row with v6.2 file/heading/test pointers, finding, remediation, exact retest and accountable role. No check was silently excluded. Owner-specific Q/G choices are in a different file and are not counted as outside standards.

## Prioritized remediation

| Priority | Finding | Why it blocks progress | Required next proof |
|---|---|---|---|
| P0 | Owner-specific review checker has no required, scope-bound PM worker authorization in its full record; false/missing authorization is not rejected. | A staged process cannot safely distinguish committee review from a genuine authorized handoff. | Use v6.3 preflight → PM records the explicit handoff → handoff verifier checks the record before one worker starts. Negative tests reject missing/false/stale/scope-mismatched/wrong-worker/reviewer-as-authorizer cases. |
| P1 | No implemented source/model connector or running app exists. | The requested product boundary (local connector between local models, company knowledge layer, and existing sources) is still an architecture contract. | First product vertical slice: dummy SQL source plus preloaded loopback model; connector-only read credentials; model swap and current-value read after a separate writer update. |
| P1 | SQL Server, source permissions, CT and live-current behavior remain untested. | Synthetic in-memory SQLite cannot demonstrate the actual target database, permissions, consistency or CT-expiration behavior. | G1/G5 least-privilege SQL Server fixture; update/insert/delete/ACL revoke, CT-expired and CT-disabled paths, snapshot consistency, no-write proof. |
| P1 | No actual runtime ACL boundary, cache, prompt route, or network egress enforcement exists. | Pre-retrieval filtering cannot be inferred from a schema plan or fixture helper. | Before ranking/model/cache/export, test two principals with denied row/document/column and revoke; verify zero unauthorized candidates, citations and model-context bytes at each boundary and no non-loopback calls. |
| P1 | Runtime/offline artifact closure is unknown. | Offline defaults do not prove weights, parsers, OCR tools, dependencies, or Windows launch need no download/admin. | Pin exact builds, paths, licenses and hashes; stage all artifacts; network-blocked clean standard-user launch and DOCX/PDF/XLSX ingestion. |
| P2 | G2/G3 semantic discovery/knowledge layer, document ingestion, hybrid search and rerank are plans only. | Current proof is limited to predetermined SQL fixtures, not unseen schemas or documents. | Build progressive slices; add unseen-schema, Arabic/mixed document, qrel, conflict/ambiguity, parser span/table, and reranker ablation tests with independent expected evidence. |
| P2 | Model quality/latency, user benefit, UI, concurrency and pilot are not measured. | A SQL microbenchmark or wireflow cannot support an app-quality, model-speed, scale or usability claim. | Named-hardware matched model+RAG benchmark; first-verified-answer p50/p95; real intended-user task study; overload and recovery; later human pilot decision. |

## Clean-copy baseline rerun

The existing v6.2 archive hash matched its recorded expected SHA. I extracted it to a temporary directory outside the workspace and reran the package commands without invoking its builder (which would overwrite the v6.2 ZIP). All passed:

- tools/check_v62_kit.py: 18 matrix rows, 13 role profiles, 23 skills.
- python -m unittest tests.test_review_record -v: 18 passed.
- Preflight and full synthetic review examples: both emitted their explicitly non-approving structural status.
- poc/v6_validation/check_bundle_integrity.py: 55 Markdown links, 120 formula IDs, 23 skills and owner/config checks passed.
- poc/v6_validation/validate_fixtures.py: 26 SQL examples × base/renamed fixtures (52 executions), 7 formula/grain controls, 8 Q26b in-memory checks, and 2 read-only source-delete denials passed. The harness explicitly states it does not exercise product runtime; SQL Server service was not run.
- poc/v6_1_core_validation/run_core_harness.py: six named checks passed against synthetic in-memory SQLite only.

The recorded repeated SQL query comparison in this run had exact result parity: both indexed and forced full-scan query returned 170675; plans were index SEARCH vs full SCAN; 80 repetitions measured indexed p50/p95 1.1541/2.2871 ms vs scan 10.5407/14.6511 ms (9.133×/6.406× scan-to-index ratio); index creation 94.357 ms. FTS vs same-result scan p50 was 5.6021 vs 5.1867 ms (0.926× ratio) and p95 7.9656 vs 8.7476 ms (1.098×): mixed. These are one local synthetic microbenchmark run, not model or application latency and not a performance guarantee.

The fixture catches examples where a naïve calculation is wrong: mean interval service level is 76.0577% while recomputing the total numerator/denominator yields 64.3739%; a false interval-only join multiplies the two facts 6×; a date-only daily/interval join multiplies closing backlog 288×. Those fixture outcomes are useful regression cases, not evidence that a product engine can discover or prevent the errors.

## What public projects contribute—and do not prove

The research review found complementary existing modules rather than one drop-in product: RAGFlow’s Quickstart explicitly checks parsed chunks, then retrieval, then citations; Onyx’s connector code separates full load, incremental polling/checkpoints and ID-only pruning and has connector-specific tests; WrenAI keeps semantic meaning in explicit MDL/project artifacts and exposes schema linking, value profiles, ambiguity, dry-plan/repair and golden NL-SQL workflows. AnythingLLM gives a local single-user desktop interaction reference; PrivateGPT is an API layer around an external compatible model server; Docling documents air-gap use only with all required parser artifacts staged; llama.cpp offers documented reproducible serving benchmarks. These products have different deployment and license/dependency properties and none supplies this app’s requirements in the current package.

Specific current-upstream pages, versions/licenses, module links, measured project workflow details and constraints are in [V6_3_RESEARCH_COMPARISON.md](V6_3_RESEARCH_COMPARISON.md). Primary references include [RAGFlow v1.1 release notes](https://github.com/infiniflow/ragflow/blob/main/docs/release_notes.md), [Onyx connector contracts](https://github.com/onyx-dot-app/onyx/blob/main/backend/onyx/connectors/README.md), [WrenAI architecture](https://github.com/Canner/WrenAI/blob/main/docs/core/reference/architecture.md), [AnythingLLM desktop scope](https://github.com/Mintplex-Labs/anythingllm-docs/blob/main/pages/installation-desktop/overview.mdx), [Docling offline FAQ](https://github.com/docling-project/docling/blob/main/docs/faq/index.md), and [llama.cpp benchmark protocol](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/bench/README.md).

## Execution plan for Opus after a real work order

1. Start with the [v6.3 start guide](../docs/V6_3_START_HERE.md), record one real user need, baseline, measurable benefit and explicit no-value condition, and tie the task to exact G and matrix rows.
2. Search the checked-out kit and current upstream ready code before custom implementation. Record candidate version/commit, exact source module/API/example, license per path and model artifact terms, dependency/advisory/provenance evidence, offline/zero-install fit and reason for select/reject.
3. Write frozen work order/test plan; bind input artifact hashes and canonical scope hash. Obtain 2–4 distinct reviewer contexts covering technical/reuse, security/offline where material, and value. Keep votes independent until received; dissent, missing test/source evidence, unsafe flag, or no-value condition means revise with a new hash or stop.
4. Run the preflight command in the start guide as a structural example only. In an actual task, the PM/orchestrator makes a separate explicit worker decision after unanimous review; bind PM actor, work order, scope and one worker, then verify with the new handoff mode. This command does not authorize; it checks that the PM’s recorded handoff is complete. No worker starts until that explicit PM decision exists.
5. One assigned worker implements the smallest reuse-backed slice in a clean, synthetic fixture. The independent validator runs positive and negative tests, the read-only auditor reviews exact diff and evidence, the challenger seeks counterexamples, the client proxy gives only labeled hypothetical feedback, the area manager records the gate view, and PM makes the final internal recommendation.
6. Advance a gate only with its explicit exit evidence, expected client outcome and independent verification. Keep runtime status unverified until the product behavior exists and is actually tested. Pilot/enterprise changes stay under existing owner/deployment gates.

## Detailed materials

- Frozen checklist: [V6_3_EXTERNAL_CHECKLIST.json](V6_3_EXTERNAL_CHECKLIST.json) (20 checks); checksum in V6_3_EXTERNAL_CHECKLIST.sha256.
- Owner overlays: [V6_3_OWNER_ADAPTATIONS.md](V6_3_OWNER_ADAPTATIONS.md).
- Per-check findings and exact retests: [V6_3_READINESS_LEDGER.json](V6_3_READINESS_LEDGER.json).
- Full gate and 18-row trace: [V6_3_GATE_MODULE_CROSSWALK.md](V6_3_GATE_MODULE_CROSSWALK.md).
- Public comparator research: [V6_3_RESEARCH_COMPARISON.md](V6_3_RESEARCH_COMPARISON.md).
- Checker limitation: it validates packet shape and actor/hash consistency only; it cannot authenticate a context, prove an actual reviewer read the evidence, inspect evidence truth, establish runtime security, or prove client value.
