WORKER RULES: no skills (other than re-reading the SKILL.md files named in the scope), no ~/.claude, no relays or other models.
# K2 FIX ROUND 1 of max 3. Both Tier-F auditors returned FAIL on your commit 472be51.
Read both reports in full:
- GPT Sol: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\K2-audit-gpt.md (5 blockers, 6 majors)
- Claude Sonnet: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\K2-audit-claude.md (9 majors, 11 minors)
Many findings overlap: M4 mix formula, M1/M2 inference, M6 delete/revoke, B3/M5 concurrency and crash, M9 egress, the config keys vs schema, unsupported vector values, and restore.

## PM rulings (binding)
1. Config: use the REAL keys from I\config\config.schema.yaml. Where a contract needs a new key, list it in a per-contract "Config key map" (existing key | new key, type, default, range, "schema change at G1 work order"). Do not edit the schema in K2 (docs only).
2. Fixtures: define a small fixture dataset in docs\contracts\FIXTURES.md: tables, rows, principals and grants. Every vector's expected value must be derivable from it by hand or by reference SQL written next to the vector. Fix SEM-M3-016.
3. Egress (M9) must work for a standard user with no admin:
   - Pass the validated IP literal to drivers (no re-resolution).
   - Resolve DNS only inside the guard, against the allow-list.
   - Python-level socket guard for in-process code.
   - Child processes (llama-server) started by our launcher, bound to 127.0.0.1, given no proxy environment, with outbound connections checked by a periodic OS connection-table scan (psutil); kill on violation.
   - Execution evidence: an OS packet/connection log at G-gate.
   - Anything needing admin (a firewall rule) is OPTIONAL hardening and becomes owner decision OD-07.
4. Publication: one global commit mutex. A new generation = previous active + this source's delta, rebased under the mutex. Add a heartbeat lease with stale-run reclaim, orphan v<NNN> recovery, and monotonic generation numbers. Align the naming.
5. Restore: acl_epoch = max(backup, last-known) + 1. A separately kept revocation ledger keeps revoked or disabled principals denied. All sessions are invalidated. An admin re-confirms grants. Add a full disaster-recovery vector.
6. Access: one authority (auth_acl.sqlite). The schema's roles.* becomes a bootstrap seed only (state it in a "Supersedes / schema changes" section). DENY always wins (fix the contradiction).
   - Pre-query AND post-execution epoch recheck before return, cache write or export.
   - Add vectors for cross-principal cache isolation, in-flight revocation and deleted-at-source.
   - Add a connector capability → behaviour matrix (no live revalidation → max-age bound, then refuse).
7. Add OD-05 (connector without live revalidation), OD-06 (backup target and encryption) and OD-07 (optional admin firewall hardening) to OPEN_ITEMS, with default, user impact and decision gate.
8. Add 3 new CHECKS: every cited config key exists in the schema or is listed as a new key; every vector references a defined fixture; message-assertion vectors exist for each user-facing message.
9. Remove the personal path in ENF:120 (use a repo-relative path).

## Answer every finding from both reports
For each finding ID, answer `fixed` (file:line) or `disagree` + evidence. Fix all blockers and majors. Fix the minors unless you disagree with evidence.
Then re-run all CHECKS.md commands, the 81 unit tests and check_agent_skills, and paste the output. Commit locally as checkpoint "K2-fix1"; the message ends with: Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Never run build_golden.py, run_core_harness.py, or build_v64_bundle.py without --check.
Report: VERDICT; per-finding table (ID → fixed/disagree → evidence); checks output; commit hash.
