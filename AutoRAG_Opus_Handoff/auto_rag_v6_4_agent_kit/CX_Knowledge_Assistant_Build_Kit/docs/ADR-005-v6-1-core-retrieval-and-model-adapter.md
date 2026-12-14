# ADR-005: v6.1 core reuse, retrieval and local model adapter

**Status:** technical POC baseline accepted by owner, subject to existing progressive proof gates (Q19); not a request for a new owner approval. Product decisions Q01–Q26b and D14 remain binding. **Scope:** design plus local synthetic proof only; this ZIP has no product runtime.

## Decision

Reuse the current v6 requirements, SQL fixtures, golden questions, and `poc/v6_validation` proof conventions. Preserve D14: SQLite FTS5 for lexical search plus pinned LanceDB 0.42.1 for embedded vectors and hybrid retrieval, subject to parity, dependency/license, offline-bundle, pre-ranking ACL, deletion and performance gates. Do not silently upgrade to a prerelease. A small standard-library SQLite harness is the runnable fallback/comparator; it does not substitute for the pinned target proof.

Keep source adapters, semantic/knowledge layer, retrieval, policy, model adapter, verification and UI behind explicit interfaces. Deterministic approved metric queries and exact identifiers are the fast path: parameterized bounded read-only SQL, no model call. Text questions use FTS5. Paraphrase or mixed Arabic/English questions may use hybrid FTS + vectors and reciprocal-rank fusion; reranking is optional and only retained if held-out quality gain justifies measured latency. The local model drafts explanations/plans only; a typed validator, policy gate and independent verifier decide what may execute or be shown. Never give the model source credentials or a direct DB tool.

Connect a user-started local model process through a published loopback HTTP interface. LM Studio is an optional adapter test/reference because its docs show a local server and OpenAI-compatible chat/model/embedding endpoints; the product neither requires nor redistributes LM Studio. Do not set CORS or a non-loopback bind by default. Model artifact licensing is distinct from LM Studio app terms. Offline operation means required model/parser artifacts already exist locally; catalog searches, downloads and app-update checks require internet and are outside runtime.

Freshness is defined by Q26b: a “latest/current” query reads source data live under the requesting principal and policy. Invalidation uses source commit/watermark and ACL epoch; unvalidated answer caches are bypassed. Refresh stages deltas and tombstones, verifies and atomically publishes; failed refresh keeps the previous verified index but cannot answer “latest” from it. Without CT/CDC permission, bounded snapshot reconciliation must detect deletes; CT is optional and requires source-owner enablement.

## Why this is minimal glue

The v6 archive contains no application runtime. Reuse v6 fixture/validator, SQLite and existing platform APIs. The only new runnable code is a small synthetic harness that exposes/validates interface behavior; it does not implement production SQL parsing, auth, indexing or model serving. No new dependencies are installed. Candidate parsers/retrievers are evaluated in the linked reuse matrix; adopting any requires a separate documented license/offline/packaging decision and tested adapter.

## Interfaces and security invariants

`SourceAdapter.inspect()` returns allowlisted metadata; `SourceAdapter.live_read(typed_plan, principal)` returns bounded authorized evidence. `PolicyGate.authorize()` must run before scanning/indexing, candidate generation/ranking/reranking, cache, model context, SQL and export. `KnowledgeStore` records stable semantic IDs, source commit/version, ACL epoch, content hash and tombstones. `Retriever` routes exact identifiers to exact/lexical indexes and natural-language text to FTS or hybrid search. `ModelAdapter.complete()` gets only permitted, minimized context and has no source tools. `Verifier` checks result values, source version, SQL/formula and evidence references independently. `Renderer` shows only permitted evidence and freshness.

Cache key must include principal + policy/ACL epoch + source version/watermark + knowledge version + model/prompt contract. For a “latest” query use a live source check or bypass answer cache. Revoke before retrieval, not after. Database statements are read-only, parameterized, bounded, and compiled from typed plans. Indexing and query execution use separate bounded resource queues; overload returns a clear wait/defer outcome and never leaks unauthorized cached content.

## Evidence and proof status

Research links and qualification are in `docs/V6_1_CORE_ARCHITECTURE_AND_RESEARCH.md`; every implementation phase, linked code/API, benchmark dataset/method, baseline, metric, threshold and status are enumerated in `docs/V6_1_REUSE_AND_BENCHMARK_MATRIX.md`. Synthetic proof IDs and outputs are in `poc/v6_1_core_validation/`. LanceDB and neural model speed/quality have not been measured here. GPT comparison results are intentionally blank until run with approved public/synthetic data.
