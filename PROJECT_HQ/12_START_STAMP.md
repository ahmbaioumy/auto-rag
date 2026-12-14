# START STAMP — G0 AUTHORIZED (2026-12-15)

- **Decision:** **GO for G0 (with conditions C1–C4 below)**
- **Judge:** Opus (PM), final
- **Stamped Commit:** `99c8824` (`99c88243a61bc162f99751651b46e81b7648f754`)
- **Kit ZIP SHA-256:** `648fd4b98ccc07290c218cd710580070f5bf2ea49e8f5c5d19d21060ed66e519`

## Evidence Base

- **Independent validator (`PASS`):** [run-start-validate2.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/run-start-validate2.md) — `124` unit tests OK, `12/12` `CHECKS.md` checks (`110` vectors, `24` messages, `100` OWN-10 rows, `ZERO_IT_POC_OK`), `check_agent_skills.py` OK, `build_v64_bundle.py --check` OK (`248` members), fresh-clone check OK, and bypass spot checks rejected.
- **Skill-based audits (2 rounds):**
  - Round 1: Auditor A (Gemini Neon, [start-audit-A.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/start-audit-A.md)) and Auditor B (GPT Sol, [start-audit-B.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/start-audit-B.md)) found issues; all blockers/majors/minors fixed in [stamp-fix-report.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/stamp-fix-report.md) (`221e3bb`) and [own19-report.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/own19-report.md) (`99c8824`).
  - Re-checks: Auditor A ([run-start-recheck-A.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/run-start-recheck-A.md)) and Auditor B ([run-start-recheck-B.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/run-start-recheck-B.md)) both returned **`start_with_conditions`**.
- **Platform reuse check:** [PLATFORM_REUSE_CHECK_2026-12-15.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/PLATFORM_REUSE_CHECK_2026-12-15.md) — no whole-platform replacement; BORROW DESIGN references added to `REUSE_MAP.md`.
- **User & client discovery:** [13_USER_DISCOVERY.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/13_USER_DISCOVERY.md) — completed and gaps closed/tracked.
- **Owner decisions recorded:** `OWN-09..OWN-19` binding in `docs/OWNER_DECISIONS.md` and `PROJECT_HQ/01_GOAL_AND_RULES.md` (zero IT / PC-admin requirements for the POC per `OWN-19`).

## Conditions (Tracked in `docs/OPEN_ITEMS.md`)

| ID | Gate | Condition | Source |
|---|---|---|---|
| **C1** | **Before G1** | Make authentication options consistent with `OWN-18`: remove or lock the `sql_table` option in `ACCESS_CONTRACT.md` and `config/config.schema.yaml`. | `run-start-recheck-B.md` (major) |
| **C2** | **Before network-share backups enabled (G9)** | OS-level SMB traffic is not visible to the Python socket guard or `psutil`. Document that the backup share host is an allowed host and verify it by standard-user means. | `run-start-recheck-A.md` (major #1) |
| **C3** | **Before `model.source = company_model_api` enabled** | Define HTTPS host validation and CA trust using only the Windows user certificate store, with no admin rights. | `run-start-recheck-A.md` (major #2) |
| **C4** | **Before shared-PC Mode B ever enabled (`post-POC`)** | Fix the combined `ALLOW` + `DENY` bypass of per-role snapshots (publish snapshots for effective permission sets after all DENYs, or keep Mode B disabled). | `run-start-recheck-B.md` (major) |
| **Minors** | **First G0 doc edit** | Fix the minor items listed in `run-start-recheck-A.md` and `run-start-recheck-B.md` (incl. Check 12 scope hardening). | Both re-checks |

## Next Step

Proceed to freeze the `WO-G0` scope packet (product-code root, both target PCs, `OWN-12`, `PUB-FEAS-023`, `OFF-FWD-016`, `OI-02`, and standard-user `OWN-19` proof methods).
