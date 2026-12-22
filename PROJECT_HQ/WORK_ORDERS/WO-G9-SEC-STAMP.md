# WO-G9-SEC — PM Plan Stamp

- PM: Opus PM, 2026-12-21. Authority: Opus PM approves plan v2 for build under `OWN-20`, Lean bar 2026-12-21 (`07_DECISIONS_LOG.md`).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-plan-v2.md`, SHA-256 `60844ba27ea0f470182b56c5206c389f46a08cb5a94a32bcb611d4ca3f5dff17` (frozen; changes need a new version and a new stamp).
- Tier: F (access isolation, session/auth lifecycle, resource limits, egress prevention, recovery, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: plan author GPT Astra (`gpt-6-astra`). Plan challenge agy Gemini Neon (`run-G6G9-planchal`): v1 BREAKS → v2 (`run-G6G9-plan-v2`) → verify-only re-check (`run-G6G9-planverify`): HOLDS, all `GATE-BLOCKING` closed.
- Builder lane & Rule A7: PM assigns eligible builders; never review own work; preserve A7 restrictions on Luna and oracle-checked metric implementation; result challenger must NOT be GPT Astra (planner) — use a Claude-family challenger.
- Scope highlights: local `auth_acl.sqlite`/session/lockout/bootstrap enforcement (`ACCESS_CONTRACT` §§5/7); signed session tokens using Python stdlib `hmac`+`base64`+`json` (no `itsdangerous` dependency); `model_adapter.py` wait/deadline/cancellation repair and end-to-end `conversation.max_answer_sec` budget; four saturated load tiers + recovery reusing G7 harness; PII canary audit/log checks and main/child IPv4/IPv6/UDP egress prevention; `OWN-10`/`19` compliance and `G9-MANUAL-DRAFT.md`. G8 admin/CSV screens remain deferred. OD-06 network-share backup replication: not in G9; owned by G10; destination awaiting owner.
- Sequencing: S-A implements core `auth_acl.sqlite`/session/lockout/bootstrap controls and `model_adapter.py` repair. S-B starts only after G4, G5, and G6 are merged to `master` (with exact SHAs recorded) and G7 timing/hardware harness is available.
- Gate rules: zero internet runtime egress; bind `127.0.0.1`; standard-user `single_pc` (`OWN-19`); affected test modules locally, full suite on private Windows CI; back up kit edits to `_backup_before_G9/` and validate with `build_v64_bundle.py --check` only; never run `build_golden.py` or `run_core_harness.py`.
- Approved to start: S-A; then S-B after G4+G5+G6 are merged to `master`.

## Amendment 2026-12-22 (top PM ruling)

- OD-06 wording in the plan and in this stamp changed to "not in G9; owned by G10; destination awaiting owner". No G9 build change; sequencing and approval unchanged.
- Plan SHA-256 before: `c5a99265a2f532694a59f74980aaa37d27188201bd2e5ba1a3da50a169f1ff06`.
- Plan SHA-256 after: `60844ba27ea0f470182b56c5206c389f46a08cb5a94a32bcb611d4ca3f5dff17`.

## Top PM notes 2026-12-22 (stamp notes only, no plan edit)
- S-B binding items: bounded fair writer access at C+Q load; plain refusal message on commit-lock timeout; step-5 hold mixed-generation test tests-first before `knowledge_store.py` changes; S-B targets reader p95 <= 2 s / worst <= 5 s with 8 readers at normal load (17.33 s / 9.59 s are measured worst cases, not targets); publish has a clear upper limit < 30 s lock wait.
- Open security item: llama-server child preventive blocking (what a standard user can do: AppContainer + loopback limits); the top PM decides before G9 exit.
- New item S1-N (not in fix round 1): `.sock` transport, built-in runner default (`OWN-24`), only `llama-server.exe` by hash. Round-3 recovery design, rulings N1-N3, OWN ledger key, MSG-SEC-11/12/13 (one G9 kit step): see `07_DECISIONS_LOG.md`. `G9 audit after fix1`: Sol re-audit + Neon second auditor; result challenge by claude-alt Opus after 10:00 local.
- Merge rule: G9 takes in the current master right before its first test run (one merge commit, conflicts listed).
- S-B1 (top PM): the full G3 proof set also runs with the held pin as part of S-B1's exit (G3 evidence untouched); only ONE mode ships: if "held" passes, `per_read` is an internal fallback for separate processes, NOT an admin setting; S-B1 plan v2 at most 3 pages; if Neon/Sol still find a blocker in v2, the prototype numbers decide before any v3.
- Round-3 details (top PM): SQL path and company API use ONE shared masking function; a planned key change = a signed handover entry; recovery leaves untrusted rights disabled until an admin confirms; cut-off end / old copy = vault counter in S-B2 (named limit until then); a backup restore also needs the recovery code; "start again with an empty sign-in store" never gives access to old data under a new admin; "wrong password" only for a wrong password.
