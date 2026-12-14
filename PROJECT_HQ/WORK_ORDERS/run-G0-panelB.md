**SCOPE_HASH:** `0924f764fdc66f5eb757879d8a77542c2c8074e7e5339376e1416a63b49314c0` (PM-supplied; not independently computed).

**VERDICT: approve_with_changes**

**REQUIRED CHANGES**

1. Reframe Step 7 as bounded detection evidence, explicitly retaining the native short-burst leakage risk. Specify a 30-minute observation, engine **and** descendant PID coverage, TCP/UDP, and fail-closed behavior on monitoring failure. Separate disconnected offline operation from guard validation; neither establishes zero packets ever.
2. Add the contract’s manifest trust anchor outside mutable staging, plus an artifact-and-manifest simultaneous-tampering negative case. Verify artifacts before installation/execution and weights on every load. Pin the complete transitive inventory, retain licence notices, distinguish approved LGPL/MPL obligations from prohibited licences, and prohibit runtime repair downloads.
3. Keep SQL connectivity disabled until the actual `pymssql`/FreeTDS TDS path demonstrates certificate-name validation before login. Label the generic TLS endpoint test as component evidence only; the byte-passthrough forwarder does not perform certificate validation. Require a valid-certificate positive control alongside mismatch rejection. If unavailable, retain the deferral; require no IT installation or certificate-store changes.
4. Extend Step 8 with explicit Windows vault backend verification, forced vault-unavailable refusal, no plaintext file/env/log fallback, synthetic credentials, and credential/task cleanup. Record actual task execution separately from vault access; do not infer vault failure merely from sign-out.
5. Make Step 10 execute the staged runtime from a clean copy without developer environment/cache dependencies. Preserve dev-PC-only claims and list target-PC validation as outstanding.

**FINDINGS**

Paths below are relative to `PROJECT_HQ/WORK_ORDERS/`.

- **[major]** `WO-G0-plan.md:172` — Disconnected-or-guard-active alternatives and simulated child detection do not substantiate the stated zero-egress exit criterion; engine-native coverage is omitted.
- **[major]** `WO-G0-plan.md:144` — Single-file tampering test omits `OFF-TAMP-014` and its external manifest trust anchor.
- **[major]** `WO-G0-plan.md:214` — “0 copyleft” contradicts explicitly approved LGPL-2.1 `pymssql` and MPL runtime components.
- **[major]** `WO-G0-plan.md:197` — Attributes hostname rejection to the forwarder; generic TLS evidence cannot establish FreeTDS validation.
- **[major]** `WO-G0-plan.md:179` — Vault happy-path write/read/cleanup leaves failure handling and plaintext fallback untested.
- **[major]** `WO-G0-plan.md:204` — Unit-suite commands do not establish the promised clean-copy runtime validation.
- **[minor]** `WO-G0-plan.md:131` — C1 is appropriately scoped; add explicit rejection of `auth.method=sql_table`, keeping related settings fixture-only.

**SKILLS APPLIED**

- `security-baseline` — Egress, vault failure, secret handling and local authentication.
- `sqlserver-readonly` — No-admin driver boundary and deferred SQL validation.
- `local-llm-ops` — Loopback isolation, artifact verification and runtime downloads.
- `desktop-cross-platform` — Dependency closure, clean-copy proof and bounded platform claims.
- `test-golden` — Negative controls and limits of simulated evidence.

Read-only review completed; no edits, tests, scripts or delegation.