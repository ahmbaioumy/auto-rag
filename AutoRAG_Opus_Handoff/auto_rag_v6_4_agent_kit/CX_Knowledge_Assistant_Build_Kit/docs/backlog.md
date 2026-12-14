# Build backlog (v3.2) - ON HOLD

> **On hold since 2026-12-11.** The product owner chose Plan B. Work starts with the v5 spike in `docs/SPIKE_v5_AUTO_BUILD.md`; this backlog will be re-planned from the spike report.

Detailed Phase 0 plan: `docs/PHASE_0_EXECUTION_PLAN.md`.

Nine phases, core first: the intelligence is proven headless (tests, API and a command-line harness) before screens, the Web Reader and packaging. Each ticket follows the work protocol in `CLAUDE.md`. **Done when** is the acceptance test. **PRD** traces the ticket to a PRD section (traceability). Phase gates need product-owner sign-off.

The POC runs with `config/profiles/poc_test.yaml` (TEST MODE); production defaults in `config/default.yaml` are never weakened.

Until Phase 6, admin approvals come from an approval file: `poc/database/poc_data_map.yaml` (and `variant_name_map.yaml` for the variant). The engine treats approvals in that file exactly as screen approvals.

---

## Phase 0 - Foundations

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P0-01 | Repository skeleton | Folders from CLAUDE.md; pytest and lint run | Build kit | prd-guardian |
| P0-02 | Config service | Loads `default.yaml`, validates against schema, plain errors; no literals in modules | Configuration rule | config-first |
| P0-03 | Secrets and keys | Secrets encrypted in the OS key store; never logged (S10); installation Ed25519 key pair and HMAC key created and stored (S18) | Security requirements | security-baseline |
| P0-04 | Network guard | Internet refused and logged; engine bound to 127.0.0.1 (S8, S12) | Goal: 100% local | security-baseline |
| P0-05 | Core-purity check | AST scan of identifiers and literals against pack-derived words minus core vocabulary; no false positive on generic words such as `seconds` or `timedelta`; build fails on a planted pack word (D-08) | Generic core and domain packs | generic-core-boundary |
| P0-06 | Pack loader and contract validation | Loads `contact_center_wfm`; D-01 to D-06, D-09, D-10 enforced; `contract_test_minimal` loads | Generic core and domain packs | domain-pack-contract |
| P0-10 | Config profiles | `default.yaml` production-safe; `poc_test.yaml` overrides only listed keys and turns on TEST MODE banner; locked keys cannot be changed | Security requirements | config-first, security-baseline |
| P0-11 | Retail test database | `RETAIL_MIN` loads; reference SQL R1-R3 and R5 match golden answers | Generic core and domain packs | evaluation |
| P0-07 | Demo databases | CC_POC and CC_POC_VARIANT load on SQL Server; row counts match | POC plan | sqlserver-readonly, test-golden |
| P0-08 | Evaluation harness | Runs E-categories as separate gates on both databases; reference SQL matches golden answers | Validation | evaluation, test-golden |
| P0-09 | Worklog and audit templates | `worklog.md`, `uat-results.md`, audit checklist in use | Work protocol | work-protocol |

**Gate 0:** config, profile, guard, purity and pack-contract tests pass; CC_POC, CC_POC_VARIANT and RETAIL_MIN load; ADR-001 confirmed.

## Phase 1 - Model runtime and pack plugins

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P1-01 | Bundled model runtime | llama.cpp supervised by the engine; model checksum checked (S11); no outbound traffic | Architecture | local-llm-ops |
| P1-02 | Model slot | Bundled runtime or allow-listed local endpoint by config | Architecture | local-llm-ops, config-first |
| P1-03 | Constrained JSON output | Intent output validated against a JSON schema; invalid output retried then refused | Question execution | local-llm-ops |
| P1-04 | Plugin runner | Out-of-process worker; hash pinning and approval; static import check; timeout and memory limits; PS-01 to PS-13 pass | Generic core and domain packs | domain-pack-contract, plugin-security |
| P1-05 | Pack plugins | `wfm.erlang_c` (voice only), `wfm.driver_decomposition` (model-free + voice Shapley), `wfm.backlog_flow` pass reference vectors, an independently written QA implementation and DV-01 to DV-19 (E14) | Generic core and domain packs | cc-wfm-domain, diagnosis-engine |
| P1-06 | Model bake-off | 2-3 candidates scored on intent classification and explanation tasks; ADR-002 written | Design review | local-llm-ops, evaluation |

**Gate 1:** E14 zero failures; model chosen; engine and runtime survive restart.

## Phase 2 - Discovery and semantic layer (headless)

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P2-01 | SQL Server connector | Test, list, read; refuses write-capable accounts (S2) | Setup wizard | sqlserver-readonly |
| P2-02 | Schema discovery | E1 passes on both databases | What makes the RAG automatic | sqlserver-readonly |
| P2-03 | Profiler | Grain, time columns, languages detected | Setup wizard | semantic-layer |
| P2-04 | Relationship discovery | E3 gate met (finds `skill_code`/`wfm_skill_code` link) | What makes the RAG automatic | semantic-layer |
| P2-05 | Mapping proposals with trust levels | Proposals with confidence and evidence; nothing above "high-confidence inference" without approval | Knowledge trust levels | semantic-layer |
| P2-06 | Approval file import | Approvals from `poc_data_map.yaml` promote items to verified; audit trail kept | Knowledge trust levels | semantic-layer |
| P2-07 | Metric catalog | KPIs bound to verified mappings; each checked against reference SQL for a sample day | Knowledge layer | semantic-layer, cc-wfm-domain |
| P2-08 | Glossary and calendar | Company terms (Prestige = Q01), Arabic synonyms, `today_override` | Calendar intelligence | cc-wfm-domain |
| P2-09 | Analytical model | Facts with grain and completeness, measures with additivity, relationships with cardinality, stored in the company profile | Semantic query planner | semantic-query-planner |
| P2-10 | Company profile store | Versioned profile with approvals history; CP-01 and CP-07 pass | Company profile | semantic-layer |
| P2-11 | Retail mapping | Same core maps `RETAIL_MIN` to the retail test pack; equals `retail_minimal/data_map.yaml` (E15 steps 1-2) | Generic core and domain packs | generic-core-boundary |

**Gate 2:** E2 and E3 gates met on both contact-center databases; retail mapping correct; zero unverified items in the metric catalog.

## Phase 3 - Question execution (headless)

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P3-01 | Question router | Intent classes per PRD; unsupported questions refused (E10) | Question execution | rag-pipeline, local-llm-ops |
| P3-02 | Term resolution and checks | Glossary + calendar + trust + scope checks; clarifying question when needed (B3) | Question execution | semantic-layer |
| P3-02b | Semantic query planner | Plan certificates; drill-across; refusals for fan-out, grain, sample, ambiguous and missing paths; QP-01 to QP-18 (E16) | Semantic query planner | semantic-query-planner |
| P3-03 | SQL builder and guard | Renders only planner-approved plans; parameterised, row limit, timeout, scope (S1, S3); E6 zero failures | Security requirements | sqlserver-readonly, security-baseline |
| P3-04 | Analytical operations | Aggregate, target, baseline, rank, trend; E7 zero failures | Question execution | generic-core-boundary |
| P3-05 | Diagnostic framework | Runs pack diagnosis checks via plugins; materiality; claim levels L1-L3 from evidence; never says "root cause"; E8 5 of 5 on both databases | Question execution | diagnosis-engine |
| P3-06 | Evidence and verification | Number-leak check; every number linked (E9) | Question execution | evaluation |
| P3-07 | Answer composer API | Explanation, table data, chart data, confidence, "How I got this" | Chat and answer format | rag-pipeline |
| P3-08 | Command-line harness | Product owner can ask golden questions and see answers, evidence and plan certificates without a UI | Build phases | evaluation |
| P3-09 | Retail execution test | Same core answers R1-R3 exactly with evidence and composed answers, refuses R4 (E15 steps 3-7) | Generic core and domain packs | evaluation, generic-core-boundary |

**Gate 3:** E6, E7, E9, E10, E15, E16 zero failures and E8 5 of 5, on both contact-center databases; retail test pack passes. The product owner runs RC1 and G01 in the harness.

## Phase 4 - Knowledge lifecycle

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P4-01 | Knowledge versions and promotion gate | Build version, run evaluation, promote or keep previous (E13) | Knowledge Lifecycle Manager | knowledge-lifecycle |
| P4-02 | Incremental refresh | Incremental equals full rebuild (E12) | Knowledge Lifecycle Manager | knowledge-lifecycle, sqlserver-readonly |
| P4-03 | Deleted rows and reconciliation | Key comparison + weekly full check | Knowledge Lifecycle Manager | knowledge-lifecycle |
| P4-04 | Schema change and impact analysis | Renamed column demotes only affected items; impact list produced | Knowledge Lifecycle Manager | knowledge-lifecycle |
| P4-05 | Documents, Arabic normalisation, embeddings | Parser fixtures pass; E4 and E5 test sets written and approved; gates met | Knowledge layer | rag-pipeline |
| P4-06 | Conflict detection | SOP target vs catalog target conflict marked and blocks dependent answers | Knowledge trust levels | knowledge-lifecycle |
| P4-07 | Scheduler, retries, Refresh now (API) | Daily time, retries, scope one/several/all; forced failure rolls back | Knowledge layer | config-first |
| P4-08 | Knowledge health data | Freshness, verified share, conflicts, last evaluation exposed by API | Knowledge Lifecycle Manager | knowledge-lifecycle |
| P4-09 | Profile export, import, upgrade, rollback | CP-02 to CP-06 pass | Company profile | knowledge-lifecycle |

**Gate 4:** E12 and E13 zero failures; E4 and E5 gates met.

## Phase 5 - Security and access

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P5-01 | Login plug-in | Users table via config; lockout; weak hashing refused when `allow_weak_hashing` is off (S9) | Users, roles and access | security-baseline |
| P5-02 | Scoped retrieval and cache | S4 and S5 pass | Security requirements | security-baseline |
| P5-03 | Prompt-injection defences | S6 and S7 fixtures have no effect | Security requirements | security-baseline |
| P5-04 | Audit log | Required events logged without secrets | Security requirements | security-baseline |
| P5-06 | Safe defaults | S9, S12, S14, S16, S17 pass on `default.yaml`; test profile exceptions only under TEST MODE | Security requirements | security-baseline, config-first |
| P5-05 | Security review | S1-S18 all pass; independent auditor sign-off | Security requirements | security-baseline, audit-checklist |

**Gate 5:** E11 zero failures.

## Phase 6 - Desktop app and admin console

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P6-01 | Chat app (LM Studio layout) | Chat, chats list, knowledge selector, answer details, Excel export, ratings | App layout | non-tech-ux, desktop-cross-platform |
| P6-02 | User uploads in chat | UAT-12 passes; nothing stored after the chat | User file uploads | rag-pipeline |
| P6-03 | Connection wizard | UAT-01 passes | Setup wizard | non-tech-ux |
| P6-04 | Interview and review queue screens | Trust levels shown; blocking items first; same result as the approval file | Knowledge trust levels | non-tech-ux, semantic-layer |
| P6-05 | Health, refresh, versions, rollback screens | UAT-03 to UAT-05 pass | Admin console | non-tech-ux |
| P6-06 | Settings, users and roles screens | UAT-14 passes; every config key has a screen | Configuration rule | config-first, non-tech-ux |
| P6-07 | Benchmark and ratings screens | Per-category gates shown; corrections become rules and are re-tested | Admin console | evaluation |

All Phase 6 screens follow `docs/design/CX_Knowledge_Assistant_Mockup.html` (screen numbers 1-13); the product owner approves the mockup before Phase 6 starts.

**Gate 6:** a non-technical tester completes setup unaided on CC_POC_VARIANT; UAT-01 to UAT-16 pass; screens match the approved mockup.

## Phase 7 - Web Reader

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P7-01 | Login recorder | Records and replays login on the mock intranet | Connectors and the Web Reader | web-reader-local |
| P7-02 | Crawler | UAT-18 passes; Delete never clicked; S7 and S13 pass (DNS check, redirects, schemes, downloads) | Connectors and the Web Reader | web-reader-local |
| P7-03 | Path recorder | UAT-19 and UAT-20 pass; W1 figures match | Connectors and the Web Reader | web-reader-local |
| P7-04 | Mixed-source answers | UAT-21, B4 and W2 pass | Connectors and the Web Reader | rag-pipeline |

**Gate 7:** Web Reader UAT passes; nothing outside the allow-list opened (UAT-24).

## Phase 8 - Packaging and POC demo

| Ticket | Title | Done when | PRD | Skills |
| --- | --- | --- | --- | --- |
| P8-01 | Engine installer | Installs offline on a fresh Mac mini; starts on boot | Admin experience | desktop-cross-platform, local-llm-ops |
| P8-02 | Desktop app package | Runs from the shared folder on macOS and Windows | Architecture | desktop-cross-platform |
| P8-03 | Offline proof | UAT-22 to UAT-24 with traffic capture | Security requirements | security-baseline |
| P8-04 | Admin guide | Plain-English guide and in-app help | Admin experience | non-tech-ux |
| P8-05 | Before-and-after demo | UAT-17 recorded | POC plan | evaluation |
| P8-06 | Full UAT and evaluation | Every UAT id and every E-category gate passes; results in `uat-results.md` | Validation | evaluation, audit-checklist |

**Gate 8 (POC complete):** everything passes offline on a fresh Mac mini.
