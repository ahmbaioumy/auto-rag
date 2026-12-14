---
name: core-reuse-benchmark
description: Reuse and validate Auto-RAG core components before adding custom adapters or retrieval stages.
---

# Core reuse and benchmark workflow

1. Read the controlling `CLAUDE.md`, owner decisions, ADR-005, architecture/research, [refresh research delta](../../../AutoRAG_Knowledge_Layer_Refresh_Research.md) and coverage matrix. Treat its upstream links as source leads: pin a specific release/commit and inspect current code/tests before reuse.
2. Inspect existing local code, fixtures and skills first. Record exact file/API and version; do not treat a proposal, README, model card or sample app as an implemented product engine.
3. Check source/license for each executable, model weight, data set, transitive package and UI asset. Verify no online calls, telemetry, installation/admin requirement, external endpoint default or privilege escalation violates strict offline standard-user scope.
4. Before custom code, document the missing adapter/interface, why current ready code does not cover it, lowest-cost glue, and a rollback/fallback. Preserve D14 unless measured proof rejects it and owner decision changes.
5. For every changed phase, define a held-out dataset/golden, negative controls, matched baseline, metrics, threshold and evidence path before running. Separate synthetic from company data; never send company evidence to a hosted model.
6. Run only the documented local proof command. Record environment, exact file/hash, output and limits. Do not claim unmeasured model, SQL Server, LanceDB, packaging, concurrency or security results.
7. For ingestion changes, inject a source-list truncation and a transform/embed error; prove the current generation and watermark survive, then retry and compare incremental output with a clean rebuild. Only reconcile deletes after an explicit complete-snapshot marker. Verify deny-before-retrieval, immediate ACL revocation, source freshness, no-source-write and no-egress cases. A same-model critique or self-scored confidence is not independent verification.
8. For required per-source schedules, test persisted configuration and idempotent IDs, one active run per source, bounded retry/coalescing, app exit/restart and the target OS power/auth/network conditions. A persisted job record is not evidence that a process ran. Report last-success watermark and stale status; never claim a closed or offline host refreshed.

