# v6.2 staffing crosswalk for the 18 engine rows

Use the original row ID and title from `V6_1_REUSE_AND_BENCHMARK_MATRIX.md`; this table assigns specialists and gates without changing the existing implementation/benchmark evidence. Every work order names one worker and independent validator.

| Matrix row | Primary assignment card | Mandatory reviewers | Gates / test IDs |
|---|---|---|---|
| 0 Existing requirements/proof | PM plus test validator | Value reviewer; independent auditor | G0/G10: inherited fixture and archive checks; `TEAM-RECORD-01` |
| 0a Configuration/traceability | Configuration UX + requirements analyst | Security reviewer; validator | G0/G8: `CORE-CONFIG-01` |
| 1 Source discovery/SQL Server | SQL Server connector engineer + business analyst | Security reviewer; independent SQL validator | G1/G2/G5: `CORE-DB-01/02`, `CORE-FRESH-01` |
| 2 Semantic/metric layer | Semantic modeler + domain analyst | Independent metric reviewer; value reviewer | G2/G3/G4: `CORE-METRIC-01/02` |
| 3 File extraction/OCR/chunking | Document ingestion specialist | Supply-chain/offline reviewer; document QA validator | G6: `CORE-DOC-01` |
| 4 Lexical retrieval | Search engineer | Evaluator; security reviewer | G4/G6: `CORE-LEX-01` |
| 5 Vector/hybrid retrieval | Retrieval engineer | Reuse/security reviewer; independent evaluator | G6: `CORE-HYB-01` |
| 6 Embeddings/multilingual | NLP/embedding specialist | License/offline reviewer; evaluator | G6: `CORE-EMB-01` |
| 7 Reranking | Search quality engineer | Independent relevance evaluator; supply-chain reviewer | G6: `CORE-RERANK-01` |
| 8 Local model adapter | Local inference engineer | Security/offline reviewer; model compatibility validator | G1/G7: `CORE-MODEL-01`, `GPT-LOCAL-01` |
| 9 Authorization/cache/egress | Security engineer | Independent security reviewer; auditor | G1/G5/G9: `CORE-ACL-01/02` |
| 10 Freshness/authority | Data lifecycle engineer + domain analyst | Security reviewer; independent freshness validator | G3/G5: `CORE-FRESH-01`, `CORE-PRIORITY-01` |
| 11 Mixed-source planning | Query planner + SQL/retrieval specialists | Independent challenger; security reviewer | G4/G6: `CORE-MIX-01` |
| 12 UI/setup | UX designer + frontend implementer | End-user advocate; simulated client proxy; later real users | G8: `CORE-UX-01` |
| 13 Independent verification/output | Test engineer | Auditor and challenger separate from worker | G4: `CORE-VERIFY-01` |
| 14 GPT/local comparison | Evaluation lead | Security reviewer; value reviewer; auditor | G7: `GPT-LOCAL-01` |
| 15 Scale/latency | Performance engineer | Independent benchmark reviewer; security reviewer | G7/G9: `CORE-PERF-01` |
| 16 Reporting/skills/industry packs | Pack/report engineer + business analyst | Security/ACL reviewer; domain evaluator | G6/G10: `CORE-PACK-01`, `CORE-REPORT-01` |

The cited tests marked future remain specifications until executable product code/data exists. A role assignment is not proof of that module’s existence. Existing run results and limits are in `V6_1_BENCHMARK_RESULTS.md` and `poc/v6_1_core_validation/results.json`.
