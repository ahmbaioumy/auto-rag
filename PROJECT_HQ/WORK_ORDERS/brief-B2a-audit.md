WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Independent read-only audit (validator + auditor) of the finished WO-B2a build. DO NOT EDIT ANY FILE in the kit or the backup. You may run read-only commands and the gate commands below (they write nothing except __pycache__ — run python with -B, or delete any __pycache__ you create).

Usage gate reading (PM, 2026-12-14): agy Gemini OK; GPT 5h remaining 100%, weekly 61%. Proceed.

## Inputs
- Frozen scope v4 (authoritative contract): C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-B2a-scope.md (SHA-256 4fdbe876f9655254efb4f60fdf7e0b7475d5e287cd20465c8bd703e7581e3d2c) + PM handoff notes WO-B2a-handoff.md (same folder).
- Kit I = C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\
- Pre-build copy: C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_B2a\auto_rag_v6_4_agent_kit\ — diff against it. PM verified only these 7 changed: plugins/erlang_c.py, driver_decomposition.py, backlog_flow.py (new), plugins/SPEC.md, manifest.yaml, docs/OPEN_ITEMS.md, tests/test_wfm_plugins.py (new).
- Worker claims: 74 tests OK (55 old + 19 new); check_erlang ALL PASS; validate_pack PASS; Erlang C, P1–P4, P5 vectors all match.
- Authority: plugins/SPEC.md, docs/DOMAIN_PACK_CONTRACT.md:83-104, docs/DIAGNOSTIC_VALIDATION.md (DV-01..19), docs/PLUGIN_SECURITY_MODEL.md.

## Check (cite file:line or command output for EVERY finding; no evidence = dropped)
1. Re-run gates from I: `python -B -m unittest discover -s tests -p "test_*.py"`, `python -B domain/packs/contact_center_wfm/tools/check_erlang.py`, `python -B domain/packs/contact_center_wfm/tools/validate_pack.py domain/packs/contact_center_wfm/definitions.yaml`.
2. Independently recompute (second way, e.g. your own short script or hand maths) at least: one SPEC Erlang C vector, DV-02 (threshold 0), DV-03, DV-05 (A>500 computes, no overflow), and one P-vector term. Does the code really compute, or do tests just echo constants?
3. Contract: signatures/param order/return keys exactly per SPEC.md:7 and the scope; volume 0 behaviour; fail-closed errors for bad inputs in all 3 plugins (NaN, inf, bool, negative, missing keys, empty lists, mixed/unsupported channels); occupancy null cases; timing_residual = workload-weighted formula from scope; claim_level ≤ L2 (L1 when identity broken); no "root cause" text.
4. Tests are real: do they cover every item listed in scope deliverable 5 (DV list, JSON allow_nan=False, AST over Import AND ImportFrom + forbidden calls, no unlisted .py in plugins/, manifest sha256/entry/supports_channels)? Any test that cannot fail?
5. Security/offline: imports ⊆ manifest dependencies per plugin; no I/O, network, eval; sha256 in manifest.yaml equals actual file hashes (compute them).
6. Scope fence: nothing outside the 7 files changed; SPEC.md is append-only (diff shows no removed/changed old lines); OPEN_ITEMS has the 2 notes; no DB/golden changes.

## Report (compact)
VERDICT: pass | fail
CHECKS RUN: n/total
FINDINGS (all blockers and majors; minors if useful):
- [blocker|major|minor] text — evidence: file:line | command output
NEXT ACTION: one line
