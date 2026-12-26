# Requirements Traceability Matrix (`B1–B3`, `M1–M11`, `N1`)

**Status:** Frozen pre-G1 traceability contract (WO-K2, Fix Round 2). Every gap has a frozen contract section and positive, negative, and adversarial acceptance test IDs grounded in `docs/contracts/FIXTURES.md`. Only **execution evidence** waits for the named later gate.
**Kit sources used:**
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — ranked findings B1–B3, M1–M11, N1)
- `docs/V6_3_START_HERE.md` (`ALLOWED` — G0–G10 gate sequence)
- `docs/contracts/FIXTURES.md` (`ALLOWED` — canonical synthetic fixtures `F1`, `F2`, `F3`)

---

## 1. Complete Traceability Table — Normative

| Gap ID | Severity | Contract File & Section | Positive Test IDs | Negative Test IDs | Adversarial Test IDs | Execution-Evidence Gate |
|---|---|---|---|---|---|---|
| `B1` | Blocker | `docs/contracts/SEMANTIC_CONTRACT.md` §1, §2, §3 | `SEM-ADD-001`, `SEM-RAT-002` | `SEM-GRAIN-006`, `SEM-R7-022` | `SEM-SQL-011` | `G1` (schema/planner), `G3` (end-to-end) |
| `B2` | Blocker | `docs/contracts/ACCESS_CONTRACT.md` §1, §2, §3 | `ACC-ACL-001`, `ACC-ACL-002`, `ACC-PREV-004`, `ACC-CACHE-005`, `ACC-OVERLAP-014` | `ACC-DENY-006`, `ACC-DENY-018` | `ACC-REV-011`, `ACC-XCACHE-015`, `ACC-INFLIGHT-016` | `G1` (SQL ACL), `G6` (LanceDB pre-filter) |
| `B3` | Blocker | `docs/contracts/PUBLICATION_CONTRACT.md` §1, §2 | `PUB-ATOM-001`, `PUB-CONC-016`, `KNW-RB-001`, `KNW-ROLLFWD-001`, `KNW-WM-001` | `PUB-PART-006`, `PUB-MIG-009` (**G5**, reason: WO-G3-KNOW A2), `KNW-VER-001` | `PUB-CRASH-011`, `PUB-DUR-022`, `PUB-REV-012`, `PUB-LEASE-017`, `PUB-CRSR-018`, `KNW-ATOM-001`, `KNW-GC-001`, `KNW-GC-002`, `KNW-PIN-002`, `KNW-PIN-003`, `KNW-PIN-004`, `KNW-PIN-005`, `KNW-LOCK-002`, `KNW-ORPH-001` | `G3` (build-time atomic publish, crash recovery, one-call rollback, `KNW-*`; see `PUBLICATION_CONTRACT.md` §1A), `G5` (refresh from live sources, concurrent refresh, migration `PUB-MIG-009`, the §1 item 2 rebase/merge rule) |
| `M1` | Major | `docs/contracts/SEMANTIC_CONTRACT.md` §4 | `SEM-JOIN-003`, `SEM-GRAPH-020`, `SEM-DBA-026` | `SEM-INF-015` | `SEM-CHANCE-013` | `G1` (inference & DBA caps), `G2` (calibration) |
| `M2` | Major | `docs/contracts/SEMANTIC_CONTRACT.md` §4 | `SEM-JOIN-003`, `SEM-GRAPH-020` | `SEM-INF-015` | `SEM-CHANCE-013` | `G1` (domain-agnostic fixtures) |
| `M3` | Major | `docs/contracts/SEMANTIC_CONTRACT.md` §2.2 | `SEM-ADD-001`, `SEM-RAT-002` | `SEM-ID-007` | `SEM-M3-016` | `G1` (additivity precedence) |
| `M4` | Major | `docs/contracts/SEMANTIC_CONTRACT.md` §5 | `SEM-DIAG-004`, `SEM-MIX-019` | `SEM-DIAG-008` | `SEM-M4-017` | `G4` (generic diagnosis) |
| `M5` | Major | `docs/contracts/PUBLICATION_CONTRACT.md` §3 | `PUB-DEL-002`, `PUB-LOCK-003`, `PUB-WAKE-004`, `PUB-CONC-016`, `PUB-MODE-019`, `PUB-ALWAYS-020`, `PUB-FEAS-023`, `PUB-STALE-025` | `PUB-PART-006`, `PUB-STALE-007`, `PUB-CANC-008`, `PUB-STALE-024` | `PUB-RACE-014`, `PUB-LEASE-017`, `PUB-CRSR-018`, `PUB-SLEEP-021`, `PUB-DUR-022` | `G5` (scheduler & refresh lifecycle) |
| `M6` | Major | `docs/contracts/ACCESS_CONTRACT.md` §3, §4 | `ACC-CACHE-005` | `ACC-AUTH-009` | `ACC-REV-011`, `ACC-INFLIGHT-016`, `ACC-DELSRC-017`, `ACC-VAULT-013`, `PUB-REV-012`, `PUB-DRILL-013`, `PUB-DR-015` | `G5` / `G6` (live revalidation) |
| `M7` | Major | `docs/contracts/SEMANTIC_CONTRACT.md` §6 | `SEM-VER-005` | `SEM-VER-010`, `SEM-VER-023`, `SEM-LANG-024`, `SEM-CANCEL-025` | `SEM-LEAK-012`, `SEM-SWAP-021` | `G3` / `G4` (verifier, number guard, `OWN-16`, slow-answer UX) |
| `M8` | Major | `docs/contracts/SEMANTIC_CONTRACT.md` §7 | `SEM-FREETXT-014` | `SEM-FREETXT-009` | `SEM-M8-018` | `G4` (`OD-01` resolved: `sources.index_db_free_text` default `false`; ON in dev tests) |
| `M9` | Major | `docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` §1–§3; `docs/contracts/ENFORCEMENT.md` §1–§5 | `OFF-MAN-001`, `OFF-DRV-002`, `OFF-LLM-003`, `OFF-VAULT-005`, `OFF-BKP-019`, `OFF-API-021`, `OFF-RDP-025`, `ENF-WO-001`, `ENF-DEP-002` | `OFF-CHK-006`, `OFF-HOST-007`, `OFF-VAULT-008`, `OFF-UI-010`, `OFF-BKP-020`, `OFF-LAN-022`, `OFF-MOD-023`, `OFF-SHARE-024`, `ENF-HIST-004`, `ENF-SKILL-005`, `ENF-NOIT-012` | `OFF-CHILD-011`, `OFF-REBIND-012`, `OFF-TAMP-014`, `OFF-NATIVE-015`, `ENF-REUSE-007` | `G0` (wheel/egress), `G2` (offline weights), `G9` (clean PC) |
| `M10` | Major | `docs/contracts/ACCESS_CONTRACT.md` §5, §6, §7 | `ACC-USER-003`, `ACC-PREV-004`, `ACC-BULK-023`, `ACC-MASK-024` | `ACC-PWD-007`, `ACC-ROLE-008`, `ACC-LOCK-010` | `ACC-SQLE-012`, `ACC-VAULT-013`, `ACC-BOOT-022` | `G4` / `G7` (admin UI & sessions) |
| `M11` | Major | `docs/contracts/PUBLICATION_CONTRACT.md` §4, §5 | `PUB-REST-005` | `PUB-P4-010` | `PUB-DRILL-013`, `PUB-DR-015` | `G9` (restore drill), `G10` (P4 stages) |
| `N1` | Minor | `docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` §4; `docs/contracts/ENFORCEMENT.md` §5 | `OFF-CFG-004`, `ENF-START-003` | `OFF-N1-009`, `ENF-CFG-006`, `ENF-OWN10-009` | `OFF-CONF-013`, `ENF-PACK-008` | `G0` / `G1` (startup config), `G7`/`G8` (`OWN-10`) |
| `V6-05` (G3 part) | Open item | `docs/contracts/SEMANTIC_CONTRACT.md` §10.1–§10.3 | `KNW-CONF-002`, `KNW-CONF-003`, `KNW-CONF-004`, `KNW-CONF-010`, `KNW-CONF-012`, `KNW-PROV-001` | `KNW-CONF-006`, `KNW-CONF-007`, `KNW-CONF-008`, `KNW-CONF-011`, `KNW-CONF-013`, `KNW-CONF-014`, `KNW-CONF-015`, `KNW-AUTH-001` | `KNW-CONF-001`, `KNW-CONF-005`, `KNW-CONF-009`, `KNW-ADM-001` | `G3` (conflict and authority test; defined by WO-G3-KNOW S0) |
| `V6-06` (G3 part) | Open item | `docs/contracts/SEMANTIC_CONTRACT.md` §10.4, §10.5, §10.8 | `KNW-DIV-001`, `KNW-PROV-001`, `CORE-METRIC-02-G3-01` to `CORE-METRIC-02-G3-09` | `KNW-DIV-002` | `KNW-DIV-003` | `G3` (formula provenance, grain and additivity guards); plan EXPLAIN parity and the natural-language route stay `G4` |
| `OI-19` (G3 part) | Open item | `docs/contracts/PUBLICATION_CONTRACT.md` §1A | `KNW-RB-001`, `KNW-ROLLFWD-001`, `KNW-WM-001` | `KNW-VER-001` | `KNW-ATOM-001`, `KNW-GC-001`, `KNW-GC-002`, `KNW-PIN-002`, `KNW-PIN-003`, `KNW-PIN-004`, `KNW-PIN-005`, `KNW-LOCK-002`, `KNW-ORPH-001` | `G3` (store version stamp and refusal); migration machinery `PUB-MIG-009` moves to `G5` (reason: WO-G3-KNOW A2) |
| `OWN-10` | Owner rule | `docs/contracts/ENFORCEMENT.md` §3, §5; `docs/V6_3_START_HERE.md` G7/G8 | `ENF-OWN10-010`, `OFF-WIZ-018`, `ACC-ADMUI-020` | `ENF-OWN10-009`, `ACC-SCOPE-021` | `ENF-OWN10-011` | `G7` / `G8` (`OWN-10` exit and hold criteria) |
| `OWN-19` | Owner rule | `docs/contracts/ENFORCEMENT.md` §3; `docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` §1.4, §3.5, §5 | `OFF-MAN-001`, `OFF-DRV-002` | `ENF-NOIT-012` | `OFF-NATIVE-015` | `G0`–`G10` POC (zero IT / PC-admin; Check 12) |

## 2. G3 / G5 split notes (WO-G3-KNOW A2, C6)

- `PUB-MIG-009` and the §1 item 2 rebase/merge rule of `PUBLICATION_CONTRACT.md` are execution evidence for **G5**, reason "WO-G3-KNOW A2": G3 creates schema version 1 only and has nothing to migrate, and the rebase rule needs concurrent refresh (`PUB-CONC-016`). G3 proves `KNW-VER-001` only.
- Rows `PUB-MODE-019` to `PUB-STALE-025` (M5) were missing from this table and are added above.
