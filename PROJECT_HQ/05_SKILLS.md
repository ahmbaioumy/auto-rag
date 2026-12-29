# Skills Inventory and Invocation Rules

Sources: [V6_SKILL_INVOCATION_MATRIX.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md), [AutoRAG_Agent_Skills.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/AutoRAG_Agent_Skills.md), and `C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\*\SOURCE.txt`.

## Enforcement Rule

- Every work-order brief must name the required kit and installed skills.
- Workers must read each required `SKILL.md` and report the concrete steps applied in their final report.
- `independent-auditor` verifies that required skills were read and applied (not merely cited).
- Review records carry `skills_required`, `skills_applied` (must contain every required skill) and `sources_used` (kit paths); `tools/check_review_record.py` enforces this (setup batch 2026-12-14).

## 23 Kit Skills (`CX_Knowledge_Assistant_Build_Kit\.claude\skills\`)

*(9 skills upgraded in K1 are marked `[K1-upgraded]`.)*

1. `audit-checklist` — Evidence-linked findings and unresolved-gate checks for independent audits and challenges.
2. `autorag-team` — Manual-only (`disable-model-invocation: true`) Q28/G0–G10 work-order coordination workflow (23rd skill).
3. `cc-wfm-domain` — Contact-center WFM domain rules, voice vs digital staffing, SL variants, and fixture SQL checks.
4. `config-first` `[K1-upgraded]` — Schema-first settings, defaults, help text, range validation, and UI path checks (no hidden constants).
5. `core-reuse-benchmark` — Local-first + pinned public OSS reuse comparison, license/offline fit, and benchmark evidence.
6. `desktop-cross-platform` — Standard-user Windows offline packaging, zero-admin install, and rollback checks.
7. `diagnosis-engine` `[K1-upgraded]` — Product root-cause/driver decomposition feature (G4 diagnosis; not code debugging).
8. `domain-pack-contract` `[K1-upgraded]` — Domain pack manifest, formula, plugin, and compatibility contract checks.
9. `evaluation` — Frozen dev/held-out split, retrieval/SQL metrics, negative controls, and no-tuning-on-held-out rules.
10. `generic-core-boundary` — Keeps core engine/connector domain-free (P2) and isolates domain packs behind contracts.
11. `knowledge-lifecycle` — Source refresh/delete, atomic generation promotion, freshness watermarks, and rollback (G5).
12. `local-llm-ops` `[K1-upgraded]` — Loopback-only (`127.0.0.1`) local model API (the built-in runner is the default from the S1-N build on, `OWN-24`; a user-supplied local program stays as an admin-switchable option), no-egress, and fail-closed checks.
13. `non-tech-ux` `[K1-upgraded]` — Plain-English connect → test → build → ask UX, error recovery, and usability targets (G8).
14. `plugin-security` `[K1-upgraded]` — Third-party/pack plugin hash, license, dependency, AST import, and isolation controls.
15. `prd-guardian` `[K1-upgraded]` — Traces requirement/decision changes through owners, tests, and v6.4 G0–G10 gates.
16. `rag-pipeline` — Document parsing, Arabic/English chunking, provenance spans, retrieval, and citation tests (G6).
17. `security-baseline` — Threat-control checks for login, ACL-before-retrieval/cache/model/export, and audit logs (G9).
18. `semantic-layer` — Schema discovery, provenance/authority, grain/cardinality, and human-verified glossary/formulas (G2/G3).
19. `semantic-query-planner` — Ambiguity clarification, typed query planning, and validated read-only SQL checks (G4).
20. `sqlserver-readonly` `[K1-upgraded]` — Least-privilege read-only SQL Server metadata inspection and incremental connector tests (G1/G5).
21. `test-golden` `[K1-upgraded]` — Regression and negative freshness/delete tests with independent expected results.
22. `web-reader-local` — Intranet web-capture spec (deferred past G4; superseded by P1 at runtime — historical only).
23. `work-protocol` — Failing-test → smallest-change → focused/regression tests → challenge/audit evidence cycle.

## 8 Installed Project Skills (`C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\`)

| Skill | Source Repository | Pinned Commit SHA | License | Used By (Roles / Gates) |
|---|---|---|---|---|
| `differential-review` | `trailofbits/skills` | `c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5` | CC-BY-SA-4.0 | `security-supply-chain-reviewer`, `independent-auditor`, `independent-challenger` (Auth/ACL/Plugin, Packaging, Release) |
| `hybrid-search-implementation` | `wshobson/agents` | `36715e2bc3094d584612ec4cf91d290bfb526ac8` | MIT | `implementation-worker` (Retrieval/Optimization/Refresh, G6) |
| `llm-evaluation` | `wshobson/agents` | `36715e2bc3094d584612ec4cf91d290bfb526ac8` | MIT | `test-validator` (Tests/Proof Harness, G4/G7) |
| `property-based-testing` | `trailofbits/skills` | `c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5` | CC-BY-SA-4.0 | `test-validator`, `independent-challenger` (Code, Formula, Diagnosis, SQL, Tests) |
| `python-background-jobs` | `wshobson/agents` | `36715e2bc3094d584612ec4cf91d290bfb526ac8` | MIT | `implementation-worker` (Retrieval/Refresh, G5) |
| `python-testing-patterns` | `wshobson/agents` | `36715e2bc3094d584612ec4cf91d290bfb526ac8` | MIT | `implementation-worker`, `test-validator` (Code, Domain Pack, Diagnosis, SQL, Tests) |
| `spec-to-code-compliance` | `trailofbits/skills` | `c8b882174a4a67ef0ff56ea9eb1f02fd62e764e5` | CC-BY-SA-4.0 | `independent-auditor` (Code, Architecture/ADR, PRD, Domain Pack, Release) |
| `webapp-testing` | `anthropics/skills` | `c82f95bc9d46711013adb11f692bcd915f559ce0` | Apache-2.0 | `test-validator`, `end-user-advocate` (UX/Config Center, Tests, G8) |
