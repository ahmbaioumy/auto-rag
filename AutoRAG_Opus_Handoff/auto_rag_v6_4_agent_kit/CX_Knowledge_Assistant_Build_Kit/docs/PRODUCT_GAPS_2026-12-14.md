# Product Contract Gaps (Phase-2 Review, 2026-12-14)

**Status:** **To resolve in design work order WO-K2 before G1.**  
**Scope:** Specification review of the v6.4 planning kit (`CX_Knowledge_Assistant_Build_Kit/docs/`). No product code exists or was executed. Bare filenames below refer to `docs/` unless prefixed.

---

## 1. Ranked Findings (`B1–B3`, `M1–M11`, `N1`)

### Blockers

- **BLOCKER B1 — Semantic execution contract incomplete.**  
  - *Evidence:* `OPEN_ITEMS.md:81`; `V6_CONTRADICTION_AND_GAP_REGISTER.md:10` acknowledge no complete typed AST.  
  - *Fix proposal:* Freeze metric/plan/formula schemas, operators, units, grain, temporal/null/zero rules, and independent test vectors (to resolve in design work order WO-K2 before G1).

- **BLOCKER B2 — Required granular ACL cannot be represented by current role schema.**  
  - *Evidence:* `config/config.schema.yaml:27-32,205-209` vs `V6_REQUIREMENTS_TRACEABILITY.md:19` (current schema mainly expresses membership in one scoping dimension).  
  - *Fix proposal:* Define principal/resource/action/predicate policies, multi-role composition, default denial, and authoritative ACL epoch/versions (to resolve in design work order WO-K2 before G1).

- **BLOCKER B3 — Atomic publication is an invariant without a durable commit/recovery design.**  
  - *Evidence:* `KNOWLEDGE_LAYER_SPEC.md:152-166`; `../AutoRAG_Knowledge_Layer_Refresh_Research.md:45`; `OPEN_ITEMS.md:32`.  
  - *Fix proposal:* Specify staged generations, commit pointer, reader pinning, crash recovery, and migrations across SQLite registry, versioned files, FTS5, and vectors, keeping current ACLs outside rollback (to resolve in design work order WO-K2 before G1).

### Majors

- **MAJOR M1 — Inference recipe leaves decisive mathematics unspecified.**  
  - *Evidence:* `AUTO_RAG_ARCHITECTURE_v5.md:97-99,125-151` names chance-overlap, graph optimization, and calibrated confidence without selecting their algorithms.  
  - *Fix proposal:* Define exact statistics, optimization objectives, calibration artifacts, and missing-evidence behavior per item type (to resolve in design work order WO-K2 before G1).

- **MAJOR M2 — Blanket join exclusions threaten P2 (domain-agnosticism).**  
  - *Evidence:* `AUTO_RAG_ARCHITECTURE_v5.md:97` excludes consecutive integer keys and cycles, both possible in legitimate schemas.  
  - *Fix proposal:* Treat these as suspicious evidence requiring corroboration, and add valid surrogate-key and role-playing dimension fixtures (to resolve in design work order WO-K2 before G1).

- **MAJOR M3 — Identity participation does not establish additivity.**  
  - *Evidence:* `AUTO_RAG_ARCHITECTURE_v5.md:108-111` permits positive evidence from sum identities while separately detecting stock identities.  
  - *Fix proposal:* Define dimension-specific precedence so balances, averages, and rates never become additive merely through an identity (to resolve in design work order WO-K2 before G1).

- **MAJOR M4 — Generic "why" (diagnosis) remains explicitly unfinished.**  
  - *Evidence:* `OPEN_ITEMS.md:17,25,27`; `AUTO_RAG_ARCHITECTURE_v5.md:195`.  
  - *Fix proposal:* Specify generic decomposition/baseline/ranking and claim limits, then require independently keyed non-WFM diagnosis cases (to resolve in design work order WO-K2 before G1).

- **MAJOR M5 — Refresh host and durable job lifecycle unresolved.**  
  - *Evidence:* `../AutoRAG_Knowledge_Layer_Refresh_Research.md:53-55,93`; `V6_2_GATES_G0_G10.md:29-31`.  
  - *Fix proposal:* Operationalize D-REUSE-05 (per-user Windows Task Scheduler + in-app APScheduler); persist job/run/checkpoint state, locking, cancellation, retries, and catch-up; test sleep/logout/restart (to resolve in design work order WO-K2 before G1).

- **MAJOR M6 — Immediate revoke/delete checking lacks a connector capability contract.**  
  - *Evidence:* `../AutoRAG_Knowledge_Layer_Refresh_Research.md:40-46`; `OPEN_ITEMS.md:77-78`.  
  - *Fix proposal:* Define how each source supplies current authorization/deletion evidence, including query-time revalidation and fail-closed behavior when unavailable (to resolve in design work order WO-K2 before G1).

- **MAJOR M7 — Numeric presence is weaker than claim correctness.**  
  - *Evidence:* `AUTO_RAG_ARCHITECTURE_v5.md:190`; `OPEN_ITEMS.md:30`.  
  - *Fix proposal:* Bind each claim to metric, value, unit, filters, and period; specify citation-support verifier execution, timeout, and refusal behavior (to resolve in design work order WO-K2 before G1).

- **MAJOR M8 — Database free-text indexing remains undecided.**  
  - *Evidence:* `OPEN_ITEMS.md:18` vs `KNOWLEDGE_LAYER_SPEC.md:78`.  
  - *Fix proposal:* Approve a minimized ACL-scoped corpus exception with retention/deletion rules, or explicitly exclude DB-note retrieval (to resolve in design work order WO-K2 before G1).

- **MAJOR M9 — P1/portable packaging lacks complete dependency enforcement.**  
  - *Evidence:* `OPEN_ITEMS.md:20,76,86`; `ADR-003-reuse-and-licences.md:26,31`.  
  - *Fix proposal:* Freeze offline artifact/driver manifest (per D-REUSE-01/02) and demonstrate native-child-process egress denial on a clean standard-user target (to resolve in design work order WO-K2 before G1).

- **MAJOR M10 — User/role administration lifecycle and sessions are incomplete.**  
  - *Evidence:* `PRD.md:165-175,481`; `OPEN_ITEMS.md:33,77`.  
  - *Fix proposal:* Specify bootstrap security flow, password reset/unlock, disable/delete users, role edit/delete dependencies, last-admin protection, session invalidation, storage constraints, and positive/negative management tests (to resolve in design work order WO-K2 before G1).

- **MAJOR M11 — Backup and staged rollout lack operational acceptance contracts.**  
  - *Evidence:* `OPEN_ITEMS.md:31`; `V6_3_START_HERE.md:82`; `ADR-004-v6-connector-boundary-and-deployment.md:16`.  
  - *Fix proposal:* Define restore drills and per-stage users, topology, capacity, support, and exit criteria before company data or P4 rollout expansion (to resolve in design work order WO-K2 before G1).

### Minor

- **MINOR N1 — Superseded defaults remain machine-readable alternatives.**  
  - *Evidence:* `OWNER_DECISIONS.md:7-9` overrides `config/v6-defaults.json:19-20,49-50`.  
  - *Fix proposal:* Mark historical fields inert and validate every active configuration against P1/P3 (to resolve in design work order WO-K2 before G1).

---

## 2. Top 5 Fixes Before Building (WO-K2 Priority)

1. Freeze semantic registry, typed plan, and formula contracts with independent reference cases (`B1`, `M1–M4`).
2. Replace the single-dimension scope model with a complete permission policy and administration contract (`B2`, `M10`).
3. Specify durable generation publication, crash recovery, migrations, and non-rollbackable revocation state (`B3`, `M6`).
4. Operationalize the supported per-source scheduler host and define refresh/checkpoint/ACL capability contracts (`M5`, `M6`, `M8`).
5. Freeze the offline portable baseline and P2 proof suite, including valid surrogate joins, stocks, and non-WFM diagnosis (`M2`, `M3`, `M4`, `M9`).
