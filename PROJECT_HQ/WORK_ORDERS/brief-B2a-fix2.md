WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: WO-B2a fix round 2 — implement scope v5 amendments A1–A5 (same 7 files only).

Usage gate reading (PM, 2026-12-14): agy Gemini OK; GPT 5h ≥ 90%, weekly 60%. Proceed.

Scope v5 (re-read it): C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-B2a-scope.md — SHA-256 must be 08ee9a1808e1ba509290576807ae6dacc84e5216a662377332725b649977a755, else STOP. Section "v5 amendments" A1–A5 is your work list. Prework panel A + B both APPROVED this hash (run-B2a-panelA-v5, run-B2a-panelB-v5); PM (Opus) re-authorizes you as the same named worker.

## Step 0
Update scratchpad\read\WO-B2a-review-record.json to the v5 scope hash + the two v5 votes + PM re-authorization, then run from I: `python -B tools/check_review_record.py --preflight <file>` and `--handoff <file>`. Fail → STOP, report.
DO NOT overwrite or modify C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_B2a (it must stay the pre-B2a state).

## Panel notes (follow them)
- SPEC.md: edit the existing "Addendum (WO-B2a implementation contract)" block IN PLACE so no contradictory v4 formula remains; original pre-B2a SPEC lines stay byte-identical.
- SPEC addendum must state: baseline_days is a contiguous chronological sequence (e.g. 28 consecutive prior days), not pre-filtered to window weekdays.
- backlog_flow order: per-row identity and chain-continuity checks (→ identity_ok false, L1, warning) run BEFORE the missing-weekday PluginInputError check.
- A1 must not disturb the DV-15 four-term identity on window terms.
- P5 fixtures: re-extract read-only (sqlite uri ?mode=ro) from poc/database/cc_poc_reference.sqlite with real weekday values; cite the real SQL in the test comment (no "..." placeholders).

## After
Recompute manifest sha256 for changed plugins. Gates from I (python -B): unittest all OK; check_erlang.py ALL PASS; validate_pack.py definitions.yaml PASS. Only the same 7 files differ from the backup; no __pycache__. Do not commit.

## Report
A1..A5: done + file:line + the test that proves it
CHECKS RUN: n/total with output lines
NEW HASHES: 3 lines
DEVIATIONS: file:line or none
NEXT ACTION: one line
