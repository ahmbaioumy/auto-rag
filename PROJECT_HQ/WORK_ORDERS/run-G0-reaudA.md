**Skills Activated:** `[none]`

# TARGETED RE-AUDIT — `WO-G0` Fix Round 1 (Auditor A)

- **Diff Audited:** `git diff 4c7f522 da375f0` (7 commits, 64 files)
- **Live Read-Only Verification:**
  - `manifest.py --verify ... --verify-dpapi` → `PASS` (`verified_assets: 30`, `dpapi_anchors_verified: 1`, `AF6032E0...`)
  - `unittest discover -s autorag/tests` → `Ran 26 tests in 3.005s — OK`
  - `git check-attr -a` / `git ls-files --eol` / `git config --get core.autocrlf` (`true`)

## VERDICT: `fail`

All code/runbook fixes for **A1, A2, A4, A5, A6, A7** are resolved (including the `PUB-FEAS-023` owner flow and plain-English runbook), and there are no unresolved worker disagreements. However, **G0 fails re-audit** due to **1 NEW blocker** introduced in `011be74` (overwriting `.gitattributes` and deleting the `AutoRAG_Opus_Handoff/** -text` and binary rules) and **1 OPEN major** (**A3**: committed `proof_offline_30min.json` at `da375f0` is still the stale pre-fix idle run; completed run 3 is uncommitted in the working tree).

---

## Findings Disposition Table (`run-G0-audA.md`)

| ID | Severity | Status | File:Line / Verification | Disagreement / PM Ruling |
|---|---|---|---|---|
| **A1** | blocker | **RESOLVED** | [prove_pub_feas_023.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_pub_feas_023.py#L199-L449), [test_pub_feas_023.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_pub_feas_023.py#L53-L124) — Split schedule (`+3 min` avoiding `<2 min` `HH:MM` truncation, short `.cmd` runner, immediate exit surviving sign-out), persistent markers, `--collect` merger preserving prior states & keeping `vault_accessible: null` when missed, loud `--cleanup`. 5/5 tests pass; `signed_in` `PASS`. | 3 `PENDING_OWNER` states accepted per PM ruling. |
| **A2** | major | **RESOLVED** | [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L53-L77), [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L137-L152), [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json#L18-L54), [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py#L88), [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L451) — Directory tree hashes cover all 52 `llama_cpp` files (DLLs incl. `llama-server-impl.dll`, `libomp.dll`) and 3,936 `python` files; DPAPI weight anchor verified before launch in Steps 6 & 7. Live verify `PASS` (`30` assets, `1` DPAPI anchor). | None. |
| **A3** | major | **OPEN** | [proof_offline_30min.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_offline_30min.json#L1-L15) (at `da375f0`) — **UDP part is fixed** ([prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L155-L174), [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L320-L368), [test_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_zero_egress.py#L76-L139): separate TCP & UDP child kills pass). **Soak evidence remains open at `da375f0`:** committed `proof_offline_30min.json` is still the stale pre-fix idle run (`2026-12-14T23:48:01Z`, missing `manifest_verified_before_launch`, `dpapi_anchors_verified`, `health_probes_ok`, `max_poll_gap_ms`, `network_interfaces_snapshot`). Detached run 3 finished in the working tree (`health_probes_ok: 60`, `max_poll_gap_ms: 245.99`, `non_allowlisted_sockets: 0`, `nic_disconnected: false` with Wi-Fi up) but is uncommitted (`M` in `git status`) and not reflected in `da375f0` or `G0-EVIDENCE.md`. | None (worker noted run 3 commit pending in rebuttal). |
| **A4** | major | **RESOLVED** | [g0_proofs.yaml](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/config/g0_proofs.yaml#L1-L138), [g0_llm_system.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/config/prompts/g0_llm_system.md#L1), [g0_llm_user.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/config/prompts/g0_llm_user.md#L1), [config_loader.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/config_loader.py#L1-L29) — Operational paths, parameters, and prompts externalized with defaults + descriptions and wired into Steps 6–9. | None. |
| **A5** | major | **RESOLVED** | [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md#L1-L57) — Plain-English PowerShell setup, numbered copy-paste Steps 1–5 (`--state` → `--collect` → `--cleanup`), clear pass/fallback explanation, and plain-English recovery steps. | None. |
| **A6** | minor | **RESOLVED** | [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L12-L24), [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L98-L134), [test_manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_manifest.py#L126-L171) — Removed `MPL-2.0`/`Unlicense`/`Zlib` from global allow-list; scoped `MPL-2.0` to `python-build-standalone` & `certifi`; enforced `dynamically_replaceable=true` on `pymssql`; rejected `"/"`; extracted 35 real upstream licences incl. `wheel_certifi_LICENSE` and `llama.cpp.LICENSE-LLVM-OpenMP.txt`. | PM Fix Round 1 `certifi` MPL-2.0 exception accepted. |
| **A7** | minor | **RESOLVED** | [staging_inventory.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/staging_inventory.md#L13-L21) — Fixed `python.exe` size (`91,648` B), reconciled `httpx==0.29.0`/`pytest==9.2.0`/`cryptography==51.0.1` against Plan §4.2, externalized `cors_origins`. (`G0-EVIDENCE.md` filename retained consistently.) | None. |

---

## New Findings Introduced by Fix Round 1

1. **[blocker] `.gitattributes` overwritten in `011be74`, deleting raw-byte & binary protection rules for the stamped build kit**
   - **Location:** [.gitattributes](file:///C:/Users/lenovo/Desktop/Auto_RAG/.gitattributes#L1-L3) (commit `011be74`)
   - **Detail:** Commit `011be74` replaced `.gitattributes` instead of appending, deleting all 7 pre-existing rules:
     - `AutoRAG_Opus_Handoff/** -text`
     - `*.sha256 -text`
     - `*.zip binary`
     - `*.sqlite binary`
     - `*.png binary`
     - `*.jpg binary`
     - `*.pdf binary`
   - **Impact:** On Windows with `core.autocrlf=true` (confirmed active on this host), `git check-attr -a` and `git ls-files --eol` now show empty attributes (`attr/`) for `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/MANIFEST.sha256`, `check_kit.py`, `config.schema.yaml`, and `AutoRAG_v6.4_Agent_Kit.zip`. Any fresh Windows clone will convert kit files to CRLF and break raw-byte `MANIFEST.sha256` / `build_v64_bundle.py --check` verification.
   - **Required Fix:** Restore the 7 deleted rules in `.gitattributes` alongside the 3 new `eol=lf` rules, and commit the completed run-3 `proof_offline_30min.json` + `proof_zero_egress.json` (and update `G0-EVIDENCE.md` with its exact output, noting `nic_disconnected: false` transparently).