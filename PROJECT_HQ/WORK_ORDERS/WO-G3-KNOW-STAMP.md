# WO-G3-KNOW — PM Plan Stamp

- PM: Opus (G3 manager), 2026-12-16. Top-PM ruling (verbatim): "PM RULING (Opus, 2026-12-16): stamp G3 plan v4 now. No extra check round."
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G3-KNOW-plan-v4.md`, SHA-256 `37a23713a18e14301b50ad8dffec1192d4de58d9de830a6597c29f40027dea6f` (frozen; changes need a new version and a new stamp).
- Owner authority: "Yes, plan G3" (2026-12-16, via the top PM).
- OWNER DECISION (2026-12-16, question tool, verbatim answer): "Block and ask admin (Recommended)". Question: when two company facts clash, what should the app do? Meaning: the app refuses to answer and lists the clash for the admin to fix. This confirms plan D4/A4 (conflict → refusal, `knowledge.conflict_policy = block`, locked) and the kit rule change in A5 (knowledge-layer facts: refuse on conflict instead of "pick highest precedence, label and show both values"); it closes the precedence/conflict part of V6-05.
- Tier: F / Big-risky (user-facing numbers, data, gate exit).
- Review: plan challenge round 1 FAIL (1 BLOCKER, 6 MAJOR, 6 MINOR → v2), round 2 FAIL (2 MAJOR, 7 MINOR → v3; MAJOR 2 premise corrected: psutil already pinned and used), round 3 FAIL (3 MAJOR, 5 MINOR, 0 BLOCKER → v4, §10 C1–C8, not re-challenged per the top-PM ruling). Reports: `run-G3-chal-r1..r3/attempt-1/result.json`. Research map: `run-G3-map/G3-REQ-MAP.md`.
- Seats: plan author Opus (`claude-opus-5-5`, main). Research map: claude-alt `claude-sonnet-5-5`. Challenger all rounds: claude-alt `claude-opus-5-5` under the emergency same-family rule (launcher `emergency_same_family: true`). Every other family was limited or blocked per `quota.mjs` on 2026-12-16: GPT weekly 39% remaining, agy Claude until 2026-12-17T11:46Z, agy Gemini until ~2026-12-21, OpenCode Go until 2026-12-26, OpenCode free crashing, NVIDIA excluded (private code). The challenger ran no commands; RUN REQUESTS were not needed for the accepted findings.
- Binding must-fix items in the build: C1–C8 (plan §10). The S0, S2 and S3 auditors check each one BY NAME, citing a lower-model run of the matching test. If any of C1–C3 fails, that step fails.
- Approved to start (after the owner's go-ahead through the top PM): S0 → S1b → S1 → S2 → S3 → S4 → S5, each after its own audit PASS. Reserved (PM review first): S6 live proof, S7 docs, S8 push (owner OK) + exit.
- Gate rules: no SQL writes and no new SQL access in G3; no company or non-synthetic source (OWNER-SQL-02 lock stays); no new dependency; zero internet; zero admin (OWN-19); no password anywhere; no push before S8; never run build_golden.py, run_core_harness.py, or build_v64_bundle.py without `--check`.

## Kit rule update at stamp time (owner decision)
- See the commit `wo-g3-know-kit-conflict-rule` (separate from this stamp commit): backup `_backup_before_G3/`, SEMANTIC_CONTRACT "Deterministic Metric Resolution" text for knowledge-layer facts, OPEN_ITEMS V6-05 owner decision, kit restamp, KIT_CHECK_OK + V64_CHECK_OK. The rest of S0 stays in the build.

## S5a carried-items authorization (2026-12-17)
- Top PM approval: "Approved — S4 ACCEPTED WITH CARRIED ITEMS at 2067dc1; S5 first item = these carried items, they BLOCK G3 exit and push. Worker per OWN-21 = GPT Luna (different model from the S4 R1/R2 worker claude-sonnet-5-5, which used its 3 rounds). Prefer ONE wrapper at the store/reader boundary."
- Scope: carried store/reader boundary, post-commit result handling, redaction edge cases, and S4 minors as listed in `PROJECT_HQ/WORK_ORDERS/run-G3-S5a/brief.txt`.
- PM-endorsed 2026-12-18 (claude-alt PM): addendum written by the worker at PM instruction; scope = the S5a brief.
- No push or commit. Report and edits remain in the working tree for separate commit chore.
