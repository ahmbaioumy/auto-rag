# WO-G5-REFRESH — PM Plan Stamp

- PM: Opus (G3-finish/G4/G5 PM session), 2026-12-21. Authority: owner agreed the full-project plan and the Lean bar (2026-12-21, via the top PM); owner standing approval for tech steps (PM approves after review).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G5-REFRESH-plan-v2.md`, SHA-256 `7034452510f7587beada33304ed7cdf483e367fb8cc2577457a02683cbd29587` (frozen; changes need a new version and a new stamp). v1 kept for history.
- Tier: F (data, ACL/security, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: plan author GPT Luna (`gpt-6-luna`). Plan challenge GPT Astra (`gpt-6-astra`, different model, owner-allowed same family): v1 BREAKS, 8 GATE-BLOCKING + 2 PLAN-IMPROVEMENT (`run-G5-planchal`). PM rulings: F1, F2, F4, F5, F6, F9, F10 accepted; F3 accepted in full (top-PM ruling: in-flight revoke is a security hole → answer-assembly ACL re-check, GATE-BLOCKING); F7/F8 accepted minimal (bounded retries and multi-schedule richness → BACKLOG; settings-UI save/restart proof carried to G8 because no settings UI exists yet). Verify-only re-check Astra (`run-G5-planverify`): HOLDS, F1–F10 CLOSED, no new blocker.
- PM tech decision: source cursors live in a NEW source-cursor table, committed in the same durable transaction as publication and run status.
- Build lanes (load order GPT → agy → claude-alt → main): S-A contract + source refresh integration; S-B scheduler/settings + integrated proof. Builder per step chosen by PM at dispatch; never review own work; result review = one other-family audit + one result challenge, tagged GATE-BLOCKING/BACKLOG, one fix round, verify-only re-check.
- Data rule: the test harness may WRITE only to the owner's local SQLEXPRESS dummy databases (memory: dummy, use freely); the app connector stays read-only; never company data; `OWNER-SQL-02` (company network) stays carried.
- Gate rules: zero internet; bind 127.0.0.1; zero admin (`OWN-19`); no password in files; affected test modules locally, full suite on CI; never run build_golden.py, run_core_harness.py, build_v64_bundle.py (without --check).
- Order with G4: G5 S-A freezes the shared contract first (plan §S0/contract artifact); G4 integrates against it; G5 closure needs the G4 answer path (or the frozen minimal entrypoint) in the integrated proof.
- Approved to start: S-A now (after G3 push), then S-B.
