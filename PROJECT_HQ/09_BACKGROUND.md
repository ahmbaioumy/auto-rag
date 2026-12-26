# Background

## History

The Auto-RAG build kit (`auto_rag_v6_4_agent_kit`, handoff `OPUS-20261214-R1`) was built by the product owner with GPT Astra as a specification, governance, and synthetic-validation package (v5 → v6.1 → v6.2 → v6.3 → v6.4).

## What the Product Is (and Is Not Yet)

- **Target product:** An offline (NO internet ever; admin-approved company LAN services allowed per `OWN-14`), domain-agnostic local connector (`127.0.0.1` only, NO LAN web hosting per `OWN-15`) bridging (1) existing company SQL Server databases and documents, (2) an independently versioned company knowledge layer with scheduled per-source refresh, and (3) interchangeable local models on `127.0.0.1` (built-in runner as the default from the S1-N build on, `OWN-24`; the admin can switch to a user-supplied local program; today's code still defaults to the user-supplied server) (or optional approved LAN company model API over TLS), with a simple English UI.
- **Current state:** **No product runtime code, UI, SQL Server integration, live model runner, or executing scheduler exists yet.** The workspace contains specifications, ADRs, configuration schemas, 3 WFM pack-local calculation plugins (`erlang_c`, `driver_decomposition`, `backlog_flow`), and synthetic SQLite/golden fixtures (`124` unit tests after `stamp-fix`).

## Main Known Gaps

Phase-2 specification review identified 3 blockers (`B1–B3`), 11 majors (`M1–M11`), and 1 minor (`N1`) that must be closed in design work order `WO-K2` before G1. **K2 is closed by owner order** (`472be51`, `efaba9c`, `859472b`, `361cda9`, updated in `stamp-fix` to close start-stamp audits A & B and record `OWN-14..OWN-19`). The gaps:
- **B1:** Semantic execution contract (typed AST, formula/metric/grain/additivity rules) incomplete.
- **B2:** Granular ACL policy model cannot be represented by the current single-dimension role schema.
- **B3:** Atomic generation publication & crash recovery lack a durable commit/rollback design.
- **M1–M11, N1:** Unspecified inference math, blanket join exclusions (P2 risk), additivity precedence, generic diagnosis, refresh host/job lifecycle, revoke/delete connector contract, claim-binding verifier, DB free-text decision, offline egress enforcement, user/role lifecycle, backup/P4 rollout contracts, and inert historical defaults.

Full ranked list with `file:line` evidence: [PRODUCT_GAPS_2026-12-14.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/PRODUCT_GAPS_2026-12-14.md).
