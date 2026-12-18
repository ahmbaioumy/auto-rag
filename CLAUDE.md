# Auto-RAG Session Entrypoint

**Start every session by reading [PROJECT_HQ/README.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/README.md).**

## Core Rules
- **Manager delegates:** PM/Orchestrator scopes work orders and never codes or self-votes; only 1 authorized worker edits files per task.
- **Reuse first:** Every work order starts from `REUSE_MAP.md`; new code is thin glue or one of the 6 must-be-written components.
- **Kit policy:** Build only from `ALLOWED` kit files (or `RESTRICTED` with condition met); never build from `HISTORICAL` files; back up before kit edits.
- **Sources & skills per brief:** Every brief names kit sources used + required kit/installed skills; workers read `SKILL.md` and report steps applied; auditors verify.
- **Two-tier review (`OWN-09`):** Tier-S (5 AI steps) for small/use-case tasks; Tier-F (Full Q28) for data, ACL/security, dependencies, offline, UI, or gate exits.
- **Family independence & read-only review:** No model reviews its own work; auditor/challenger must be different model families from worker. Reviewers/auditors/challengers only read & judge — all command runs go to GPT Luna or agy Hydrogen via RUN REQUESTS.
- **OWN-10:** App is run by a non-technical admin: zero hard-coded values (all settings editable on an in-app settings page), built-in manual + glossary, simple UI.
- **Core first:** Domain-agnostic core engine (P2) and design contracts (`WO-K2`) come before use-case work.
- **Owner boundary:** Owner is final judge of correctness/definitions; escalate only target/end-state changes to the owner.
- **Offline & safety:** Zero internet ever at runtime (`P1`/`OWN-14`; approved LAN services allowed; engine binds `127.0.0.1` only — NO LAN web hosting per `OWN-15`); never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` (without `--check`).
- **TOKEN-FLOW (binding, owner 2026-12-14):** see `PROJECT_HQ/11_TOKEN_FLOW.md`; never skip skills, reuse/search or rules to save tokens.
- **OWN-11 / OWN-15 / OWN-19:** refresh host is an admin setting (`refresh.host_mode`, default `catch_up_on_wake` for `single_pc`, recommend `always_on_host` for shared PC); **POC is `single_pc` only with ZERO IT / PC-admin requirements (`OWN-19`, Check 12; standard-user `psutil`/audit/socket-guard proofs only; no `pktmon`/admin capture)**; `OWN-15` shared-PC modes (`shared_pc_remote_desktop`, `shared_pc_run_from_share`, `OD-08`) and `OD-07` firewall stay `post-POC` (`app.deployment_mode` locked read-only to `single_pc` during POC).
- **OWN-12 / OWN-13:** no fake/stub model (real ~0.5B GGUF on `127.0.0.1` via `llama-server`; G0 selects & pins SHA-256 + licence); private GitHub Actions Windows runner from G1 (owner OK before first push); Colab synthetic quality only.
- **OWN-14 / OWN-16 / OWN-17 / OWN-18:** `model.source` (`local` default | `company_model_api` | `local_first_with_company_fallback`, LAN TLS + vault key + pre-send ACL + audit); English-only questions (`MSG-SEM-05`); `privacy.mask_customer_data` ON by default (`true`, warning to disable); local app accounts always (no AD, CSV bulk import + forced first-login change + admin reset).
- **OWN-20 (PM approval & team card, 2026-12-15):** No implementation without Opus (PM) approval. Normal/Big: plan → Tier-S/F review → `PROJECT_HQ\WORK_ORDERS\<WO>-STAMP.md` + commit → team card → execute. Tiny (1 file, small, no logic/security risk): explicit PM approval line + team card. Briefs cite stamp/approval; workers refuse without it.
- **OWN-21 (fix-loop escalation, owner 2026-12-15):** after 3 failed fix rounds, PM writes a short plan and gives the next round to a different worker model if available; else stop and ask the owner.
- **OWN-22 (light review for low-risk, owner 2026-12-15):** low-risk work (docs, cleanup, simple non-security code, test-only moves) = PM approval line + worker + 1 different-family auditor + PM judge; no plan review or challenger. Full OWN-20 process stays for security/TLS, ACL, SQL/data, egress/offline, dependencies, money, user-facing numbers and gate exits.
- **OWN-23 (reuse scout, owner 2026-12-18):** round 3+ fix loops and every Big/risky step → a lower agent (Luna/Sonnet/Hydrogen) scouts ready open-source code; suggestions only; PM reads and approves the actual code before any builder uses it; new dependencies still get full review, offline vendoring and licence check.
