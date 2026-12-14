# K2 audit round 1 — Claude-family auditor (Sonnet): VERDICT FAIL. 9 majors, 11 minors, 0 blockers.
Abbreviations: C/ = I\docs\contracts\ ; SEM/ACC/PUB/OFF/ENF/TR/CHK = contract files ; SCHEMA = I\config\config.schema.yaml

Wrong test vectors:
- SEM-M3-016 (SEM:172) reuses "110, not 365" from the 3-day vector in a 7-day scenario with no data. The expected value cannot be derived.
- ACC-ACL-001 ($12,400/$45,000, ACC:133), ACC-ACL-002 ("3 chunks", ACC:134) and PUB-REST-005 depend on a fixture dataset that is never defined. Their values are asserted, not derived (scope C3 requires hand or reference-SQL derivation).

MAJOR
M-1 Config keys cited as binding do not exist in SCHEMA:
- SEM:82-83 auto_build.ind_sketch_min, ind_max_orphan_rate. SCHEMA has inclusion_min_share and chance_overlap_alpha.
- SEM:126 verifier.timeout_ms (no verifier section).
- SEM:111 diagnosis.min_effect_pct (no diagnosis section).
- PUB:27 knowledge.retain_generations. SCHEMA has knowledge.versions_to_keep.
- ACC:86 and ACC-LOCK-010 auth.max_login_attempts, lockout_minutes. SCHEMA has only auth.lockout_after_failures.
- PUB:57/63 refresh.retries, retry_delay_min, per_source.max_age_hours. SCHEMA has sql_retries, documents_retries, sql_max_age_hours, retry_count, per_source_overrides.
- OFF:65 and ENF-CFG-006 network.external_ai (not in config/).
- ACC:92 session timeouts have no key.
FIX: a "Config key map" table per contract, with existing schema key | new key (type, default, range, "schema change required at G1"). Use the real names. Either honour chance_overlap_alpha or retire it explicitly.

M-2 M2 surrogate keys contradict the chance-overlap rule.
- SEM:95 needs "pass both IND and chance-overlap", but SEM:85 rejects observed ≤ E+3√E. For dense integer surrogates E≈|A|, so they can never pass.
- SEM-JOIN-003 (priority_id 1,2,3) expects retained, but E=3 and observed=3 fails.
FIX: dense keys reach verified-proof only through declared FK, view or query-history corroboration (or a separate dense-domain rule). Fix the SEM-JOIN-003 input or its expected value. Add min_key_domain_size (SCHEMA, default 20).

M-3 M1 optimisation is not implementable (SEM:87-91).
- No w(e) combination rule.
- lambda_ambig, lambda_len, ambiguity_count and path_hop_penalty are undefined, with no defaults.
- No solver is named.
- "dev databases" are not named.
- No vector checks the objective, calibration or capping numerically.
FIX: (a) weight formula (e.g. a logistic calibrator over named features); (b) λ defaults as keys; (c) algorithm (e.g. greedy max-weight forest plus the R9 tie-break); (d) a hand-computed 3-edge example with the objective value.

M-4 M6 connector capability flags (ACC:69) have no behaviour.
- Nothing covers supports_live_revalidation=false, or deletes when supports_row_delete_delta=false.
- Not tied to PUB complete_snapshot (PUB:59).
FIX: a capability → behaviour matrix (e.g. no live revalidation → stale-bounded access with a max age, then refuse). Add a deleted-at-source adversarial vector (refused from cache and index before the next refresh).

M-5 Restore can resurrect revoked access.
- PUB:72 (b) "re-applied OR preserved" is ambiguous.
- A full restore of auth_acl.sqlite rolls acl_epoch backwards.
- PUB-DRILL-013 tests only the live-ACL case.
FIX: on any restore, acl_epoch = max(backup, last-known)+1. Revoked or disabled principals stay denied via a separately kept revocation ledger. Invalidate sessions. An admin re-confirms grants. Add a full-DR vector.

M-6 P3 per-source refresh vs a single commit pointer (PUB:22-23, 55).
- Two sources running at once give two staged generations with no merge or serialisation, so one update is lost.
- A crashed run stays "running" and blocks forever (no lease or heartbeat).
- The rename of staging→v<NNN> before the pointer move can leave an orphan v<NNN> after a crash (recovery PUB:34 scans only staging/). NNN allocation is undefined.
- Naming is inconsistent: gen_id (PUB:19) vs staging/v004 (PUB:113,116).
FIX: a global commit mutex. The new generation = previous active + this source's delta, rebased under the mutex. Add a heartbeat/lease with stale-run reclaim, orphan recovery, and aligned naming.

M-7 Native-child egress (OFF:50-54) is not implementable.
- A Job Object does not restrict network.
- Per-process firewall rules need admin, which conflicts with the no-admin target (REUSE_MAP:11,57).
- pymssql and onnxruntime run in-process.
- The DNS rebinding race is unaddressed.
- DNS queries themselves are egress.
FIX: one no-admin mechanism, e.g.:
- Pass the validated IP literal to the driver (no re-resolution).
- Run children through a loopback-only launcher with socket monitoring.
- Use an OS packet log as execution evidence.
Say what needs admin and which owner decision covers it. Add a DNS rule.

M-8 B2/M6 adversarial coverage is missing.
- No cross-principal cached-answer isolation vector. ACC-CACHE-005 is only a positive case.
- ACC:71 revalidates only before the query, with no post-execution epoch recheck before return, cache write or export. ACC-REV-011 is between requests, not in-flight.
FIX: a post-execution epoch recheck (discard on change), plus 2 adversarial vectors: cross-principal cache isolation and in-flight revocation.

M-9 B2 does not say what replaces the existing role schema.
- SCHEMA roles.definitions, scope_dimension and scope_column still exist (PRODUCT_GAPS :17,:82), while ACC:42 makes auth_acl.sqlite the sole authority. That gives two authorities.
- SCHEMA sources.sql_driver defaults to pyodbc (:66) vs pymssql (OFF:21, D-REUSE-01).
FIX: a "Supersedes / schema changes" subsection in ACCESS and OFFLINE covering roles.*, the sql_driver default, refresh.* and v6-defaults.json, each tied to a named later WO.

MINOR (should-fix)
m-1 M4 mix formula (SEM:106): r_0 is undefined and the terms double-count. Use w0Δr + Δw·r_i0 + ΔwΔr (or mid-point), plus a hand vector.
m-2 N1 manual refresh:
- SCHEMA allows refresh.mode manual, but ENF-CFG-006 expects it to fail closed. Decide.
- OFF-N1-009 does not name the activating key.
- Say who marks the v6-defaults.json fields inert.
m-3 Bootstrap (ACC:80) "token OR loopback setup" leaves a race on a shared host. Require the token, with a TTL, bound to the OS user.
m-4 Missing details:
- Session timeouts: no key or default.
- Audit append-only: no mechanism.
- auth_acl.sqlite file permissions and backup encryption.
- Constant-time hash compare.
- Atomic last-admin check under concurrency.
- The ::1 allowance (OFF:47) vs 127.0.0.1-only (OFF:65).
- No limit on allowed_cidrs width.
m-5 The SQL guard's sp_ ban (SEM:72) false-positives on columns like sp_code. Restrict it to EXEC/procedure nodes with an allowlist. R7 (sample vs complete) is missing from the planner contract.
m-6 Number-leak guard (SEM:124): "structural dates/counts" is undefined. Define the token classes and the rule for strip vs refuse.
m-7 PUB:57: a missed run marks the source stale but never triggers the catch-up that PUB-WAKE-004 assumes.
m-8 PUB §5 (80-86): the capacity and topology bands (1–10, 10–100) are unsourced. Mark them provisional or source them. Verify the Stage 3 figures against the PRD.
m-9 ENF:120 hard-codes a personal path C:\Users\lenovo\... Use a repo-relative path.
m-10 PUB:38 "forward-only" migrations vs PUB-MIG-009 "rolls back cleanly". Reword it as restore from a backup copy. State the fsync order (PUB:23-24).
m-11 TRACEABILITY pads M9 with ENF workflow tests (TR:25). Real M9 adversarial coverage is only OFF-CHILD-011 and OFF-REBIND-012. Add a manifest-tamper vector.

Also:
- Add message-assertion vectors or a column for user-facing messages.
- Decide APScheduler job store vs the refresh_jobs table (PUB:53).
- Add OD-05 (M6 policy when a connector lacks live revalidation) and OD-06 (backup target and encryption) to OPEN_ITEMS.
- New CHECKS: every cited config key exists in SCHEMA or is flagged "new key"; every test vector has a defined fixture; the corrected SEM-M3-016.
