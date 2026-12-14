**VERDICT:** **PASS** — All Round-2 findings from Claude Sonnet (`N-1..N-4`, `m-N1..m-N7`), Gemini Neon (`#1..#4`), and PM Rulings 1–6 (`D-REUSE-06`, `OWN-10`) are fixed, verified by all 11 `CHECKS.md` checks + 81 unit tests + `check_agent_skills.py`, and committed as checkpoint `K2-fix2`.

---

### Per-Finding Resolution Table

| Finding | Status | Evidence (`file:line`) |
|---|---|---|
| `N-1` (Claude major: restore & revocation ledger) | `fixed` | [PUBLICATION_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md#L112-L125) & [#L170](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md#L170), [ACCESS_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md#L117-L119): `QUARANTINE_RECONFIRM` enforced on every restore unless live local `auth_acl.sqlite` is present with `live_acl_epoch >= backup_acl_epoch`; every disable, delete, role-binding removal, and policy revocation writes an `acl_epoch`-bearing entry to `revocation_ledger.jsonl` (local + synchronous `OD-06` off-box replication when configured); `PUB-DR-015` reworded and marked synthetic POC under `OD-06` default. |
| `N-2` / `Neon-1` / `Neon-2` (major: `psutil` reuse, engine-PID watchdog, detect-and-kill, `pktmon`) | `fixed` | [REUSE_MAP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md#L32) & [#L63](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md#L63), [OFFLINE_RUNTIME_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md#L82-L92) & [#L131-L135](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md#L131-L135), [ENFORCEMENT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ENFORCEMENT.md#L88): Added `D-REUSE-06` (`psutil 7.0.0`, BSD-3-Clause, staged offline per `D-REUSE-02`); removed `onnxruntime`/native extensions from Python socket-wrapper list; extended `psutil` TCP/UDP watchdog to scan BOTH engine PID and child PIDs; stated `"detect-and-kill, bounded leakage"` with `<250 ms` residual risk; marked `pktmon` admin-run execution evidence only; added `OFF-NATIVE-015`. |
| `N-3` (Claude major: `refresh_checkpoints`, rebase merge, carry-forward watermarks) | `fixed` | [PUBLICATION_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md#L54-L66), [#L90-L92](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md#L90-L92), [#L172](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md#L172): Restored `refresh_checkpoints (source_id, last_cursor, source_watermark, complete_snapshot, updated_at)` in `meta.sqlite` advancing atomically in the same `COMMIT` as `active_generation` and `generation_watermarks`; defined partitioned rebase + cross-source conflict abort/re-extract + carry-forward of unrefreshed sources' watermarks; noted mutex-during-assembly trade-off; added `PUB-CRSR-018`. |
| `N-4` / `Neon-3` (major/minor: role-playing aliases vs M1 objective/solver) | `fixed` | [SEMANTIC_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md#L176-L180) & [#L250](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md#L250), [FIXTURES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md#L118-L129): Scoped `ambiguity_count(T)` strictly to competing paths over the same `(fact, fk_col_set, dimension)`; aligned greedy solver with `delta_Objective > 0`; updated `F1.graph_3edge` & `SEM-GRAPH-020` so distinct-FK `e1`/`e2` are both kept (`Objective = 6.00`, `ambiguity_count = 0`) while 2-hop duplicate-FK `e4` drops objective to `5.80` (`-0.20 <= 0`) and becomes R9 secondary. |
| `m-N1` (Claude minor: `SEM-DIAG-004` fixture) | `fixed` | [FIXTURES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md#L96-L103) & [SEMANTIC_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md#L247): Added `F1.fact_diag_mult` mini-fixture (`units 100→120`, `avg_price 10→9`) and pointed `SEM-DIAG-004` to it. |
| `m-N2` (Claude minor: `2/6` sample wording) | `fixed` | [FIXTURES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md#L160): Removed the `2 of 6 = 33.3%` alternative; retains only `1 of 6 = 16.7% < 0.20`. |
| `m-N3` (Claude minor: `ACC-DENY` with active `ALLOW`) | `fixed` | [FIXTURES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md#L194) & [ACCESS_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md#L172): Added `p_admin_restricted` (`bob`, `["admin", "deny_payroll"]`) and vector `ACC-DENY-018` proving explicit `DENY` overrides active `ALLOW *`. |
| `m-N4` (Claude minor: `F2.doc_corpus_helpdesk` capability & `supports_acl_epoch`) | `fixed` | [FIXTURES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md#L165-L167) & [ACCESS_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md#L101-L108): Declared connector capability rows in `FIXTURES.md` and added explicit `supports_acl_epoch` column and runtime behavior in §4 matrix. |
| `m-N5` / `Neon-4` (minor: `FormulaNode` & `QueryPlanIR` schema) | `fixed` | [SEMANTIC_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md#L78-L80) & [#L123-L127](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md#L123-L127): Added `metric_ref` and `subquery_measure_ref` to `FormulaNode` union, added `"kind": "column_ref"` in `acl_predicate.col`, and used `subquery_measure_ref` in `post_agg_formula`. |
| `m-N6` (Claude minor: `allowed_cidrs` width, hostname wording, IPv6/AAAA, TLS SNI) | `fixed` | [OFFLINE_RUNTIME_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md#L73-L81) & [#L97-L100](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md#L97-L100): Restricted `allowed_cidrs` to `[]` or `/32` (or RFC1918 `/24`–`/32` for clustered SQL, rejecting `/16`); reworded to `"non-approved host or public IP"`; enforced IPv4 `AF_INET`-only resolution rejecting IPv6/`AAAA`; documented TLS `server_hostname` SNI & Kerberos under `OD-04`. |
| `m-N7` (Claude minor: manifest trust anchor & `NULL` in `NOT(deny_pred)`) | `fixed` | [OFFLINE_RUNTIME_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md#L48-L50) & [ACCESS_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md#L71-L75): Anchored manifest SHA-256 in read-only build metadata + OS vault (`keyring 25.7.0`) outside mutable data dir; defined fail-closed SQL `NULL` semantics `COALESCE(allow, FALSE) AND NOT COALESCE(deny, TRUE)`. |
| `PM Ruling 6` (`OWN-10`: non-tech admin, zero hard-coded values, manual/glossary, Check 10) | `fixed` | [OWNER_DECISIONS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md#L12), [01_GOAL_AND_RULES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/01_GOAL_AND_RULES.md#L11), [07_DECISIONS_LOG.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/07_DECISIONS_LOG.md#L12), all 5 `Config Key Map` tables (84 rows, 9 admin-UI columns each), [ENFORCEMENT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ENFORCEMENT.md#L60-L61) & `ENF-OWN10-009`, and [CHECKS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/CHECKS.md#L99-L105). |

---

### `CHECKS.md` (11 Checks) & Gate Output
```
=== CHECK 1: TRACEABILITY & PER-GAP CATEGORIES ===
TRACEABILITY_OK gaps=15/15 categories_verified=True
=== CHECK 2: TEST VECTORS ===
TEST_VECTORS_OK total=82 unique=82
=== CHECK 3: NO TBD/TODO ===
NO_TBD_TODO_OK
=== CHECK 4: KIT CITATIONS ===
KIT_CITATIONS_OK count=21 historical=0 prose_historical=0
=== CHECK 5: DOMAIN PURITY ===
DOMAIN_PURITY_OK violations=0
=== CHECK 6: NON-WFM DOMAINS ===
SEMANTIC_CONTRACT.md: domains=['IT Helpdesk Tickets', 'Retail Sales']
ACCESS_CONTRACT.md: domains=['IT Helpdesk Tickets', 'Retail Sales']
PUBLICATION_CONTRACT.md: domains=['IT Helpdesk Tickets', 'Retail Sales']
ENFORCEMENT.md: domains=['IT Helpdesk Tickets', 'Retail Sales']
OFFLINE_RUNTIME_CONTRACT.md: domains=['IT Helpdesk Tickets', 'Retail Sales']
NON_WFM_DOMAINS_OK
=== CHECK 7: CONFIG KEYS ===
CONFIG_KEYS_OK cited=77 schema=66 new_g1=11
=== CHECK 8: FIXTURE REFS ===
FIXTURE_REFS_OK vectors=82 defined_fixtures=19
=== CHECK 9: USER MESSAGES ===
USER_MESSAGES_OK defined=14 asserted=14
=== CHECK 10: OWN-10 CONFIG MAP ===
OWN10_CONFIG_MAP_OK rows=84 code_only=0
=== CHECK 11: UNIT TESTS & AGENT SKILLS ===
Ran 81 tests in 0.074s — OK
SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only
```

---

### Commit Hash
- **`859472bb7b1528ca47a935e728fc25fdd3fdbc9f`** (`K2-fix2`)