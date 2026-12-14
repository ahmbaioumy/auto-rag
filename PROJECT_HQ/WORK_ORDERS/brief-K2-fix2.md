WORKER RULES: no skills (other than re-reading named SKILL.md files), no ~/.claude, no relays or other models.
# K2 FIX ROUND 2 of max 3, on your commit efaba9c. Both re-auditors returned FAIL with a small set of open items. Everything else is verified FIXED; do not touch it.
Read both reports in full:
- Claude Sonnet: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\K2-reaudit-claude.md (N-1..N-4 major, m-N1..m-N7 minor)
- Gemini Neon: ...\scratchpad\read\K2-reaudit-neon.md (overlaps N-2)

## PM rulings
1. N-1 restore: apply the auditor fix exactly. QUARANTINE_RECONFIRM on every restore unless the live ACL store is present with epoch ≥ backup epoch. Ledger entries carry acl_epoch. Every disable, delete and revocation writes an entry. Say where the authoritative ledger lives.
2. N-2 egress: PM decision D-REUSE-06 (2026-12-14) adds psutil (pin the current stable version; BSD-3-Clause; wheel staged per D-REUSE-02). Add it to I\docs\REUSE_MAP.md §1 and cite it in OFF.
   - The watchdog also scans the engine's own PID.
   - State that this is "detect-and-kill, bounded leakage", with a residual-risk note.
   - pktmon is admin-run execution evidence only.
   - Fix the native-extension claim (Neon) and add a native-socket vector.
3. N-3: restore refresh_checkpoints, with the cursor advanced in the same COMMIT as the watermark, plus a crash vector. Define the rebase merge rule, and carry watermarks forward.
4. N-4: ambiguity applies only to multiple paths over the same FK column set. Distinct FK columns are aliased edges. Fix FIXTURES e2 and SEM-GRAPH-020 (recompute the objective).
5. Minors m-N1..m-N7: fix them all.
6. NEW OWNER TARGET RULE (2026-12-14, binding like P1–P4):
   - The app is configured and run by a NON-TECHNICAL admin.
   - ZERO hard-coded values: every parameter, threshold, schedule, path and label is editable by the admin on an in-app settings page. Nothing may ever require a code change.
   - Each setting shows its current value, default, recommended value, plain-language hover help, and validated safe range.
   - There is a built-in manual covering every feature and setting, with an index and a glossary.
   - The UI stays simple.
   Apply it:
   (a) Add OWN-10 to I\docs\OWNER_DECISIONS.md with the text above, dated 2026-12-14, owner-approved.
   (b) In every contract's Config Key Map, add columns: admin label, plain description (hover text), default, recommended, safe range, settings-page group. No key may be "code-only". If a security limit must not be lowered, show it read-only with an explanation.
   (c) Add to ENFORCEMENT.md a rule and vector:
       - Any hard-coded value or non-editable setting = audit FAIL.
       - The manual and glossary are a required deliverable at the UI gates.
   (d) Add a CHECKS.md check: every key in every Config Key Map has all admin-UI fields filled.
   (e) Update C:\Users\lenovo\Desktop\Auto_RAG\PROJECT_HQ\01_GOAL_AND_RULES.md and 07_DECISIONS_LOG.md with OWN-10.

Answer every finding ID: `fixed` (file:line) or `disagree` + evidence. Re-run all CHECKS (now 11), the 81 unit tests and check_agent_skills, and paste the outputs. Commit locally as checkpoint "K2-fix2"; the message ends with: Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Never run build_golden.py, run_core_harness.py, or build_v64_bundle.py without --check.
Report: VERDICT; per-finding table; checks output; commit hash.
