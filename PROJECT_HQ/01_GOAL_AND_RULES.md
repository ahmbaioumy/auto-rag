# Goal and Rules

## Target (Owner Principles P1–P4)

Source: `CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md` (`P1–P4`, 2026-12-14) and `00_OPUS_HANDOFF.md`.

- **P1 — 100% Offline at Runtime:** No external APIs at runtime (`network.allowed_hosts` loopback only; model engine = user-supplied loopback). Human-staged downloads outside runtime remain allowed (`ADR-005`). Supersedes earlier private-LAN model (D22), one-shot public-site import (Q04), and external GPT comparison (Q16/OWN-05) runtime allowances.
- **P2 — Domain-Agnostic Builder:** No core code or default may special-case WFM or contact-center data. `contact_center_wfm` is strictly the first use case / test pack behind `DOMAIN_PACK_CONTRACT.md`.
- **P3 — Scheduled Per-Source Refresh:** Default refresh mode is `scheduled` with per-source schedule, max age, retries, retry delay, and `fail_closed` stale behavior (`config.schema.yaml` `refresh.*`). Proven at gate G5.
- **P4 — Staged Rollout:** (1) WFM team pilot → (2) contact center → (3) whole company. Each stage is a separate G10 gate with named pilot users and owner-defined exit criteria.
- **OWN-10 — Non-Technical Admin, Zero Hard-Coded Values & Built-In Manual (2026-12-14, Binding):** The app is configured and run by a non-technical admin. Zero hard-coded values: every parameter, threshold, schedule, path, and label is editable on an in-app settings page (nothing may ever require a code change). Each setting shows current value, default, recommended value, plain-language hover help, and validated safe range (locked security floors shown read-only with plain explanation). A built-in manual with index and glossary covers every feature and setting; the UI stays simple.
- **OWN-11 — Refresh Host Mode (2026-12-14, Binding; resolves `OD-03`):** Both refresh modes exist as an admin setting (`refresh.host_mode`). Default is `catch_up_on_wake` (runs while signed in/awake, catches up missed runs, shows data age); `always_on_host` is the optional setting with hover help.
- **OWN-12 — No Fake/Stub Model (2026-12-14, Binding):** No fake or stub model. A very small real model (~0.5B quantised GGUF, ~400 MB) runs locally on the dev PC via `llama-server` on `127.0.0.1` (slow answers acceptable). Core engine unit tests need no model. Answer quality is judged on synthetic data (optionally a cloud model with synthetic kit data only), and the final offline proof is on the high-spec PC. G0 measures the dev PC and picks the model, with licence and SHA-256 per `D-REUSE-02`.
- **OWN-13 — Test Infrastructure (2026-12-14, Binding):** GitHub Actions on a private repo (Windows runner) as a clean-PC check from G1 (needs owner's OK before the first push). Google Colab only for answer-quality checks with synthetic data. The real target PCs remain the final proof.

## Owner Role

- **Final Judge:** The product owner is the final judge of correctness, business definitions, and go/no-go pilot acceptance (engineering proposes go/no-go bars).
- **Escalation Boundary:** Only target/end-state changes go to the owner; technical implementation choices follow `OWNER_DECISIONS.md` (`D10`) and `REUSE_MAP.md`.

## Mandatory Build Rules

1. **Reuse Open Source First:** Every work order starts from [REUSE_MAP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md). New product code is written only as thin integration/glue around pinned choices or for the 6 "must be written" components.
2. **Kit Usage Policy:** Build only from `ALLOWED` kit files (or `RESTRICTED` files with their stated condition satisfied) per [KIT_USAGE_POLICY.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/KIT_USAGE_POLICY.md). Never build from `HISTORICAL` files.
3. **Core Engine Before Use-Case Work:** Generic core engine and design contracts (`WO-K2`) come before use-case work (except explicit owner overrides such as `B2a before G0`).
4. **Skills & Sources Per Work Order:** Every work-order brief must list the kit sources used and skills required; every worker report must declare the `SKILL.md` steps applied; auditors verify compliance.
5. **Two-Tier Review (OWN-09):**
   - **Tier-S (5 AI steps):** Small/use-case tasks not touching data, ACL/security, dependencies, offline, permissions, packaging, UI, or gate exits (`AI_TEAM_ROLE_SHEET.md:33-37`).
   - **Tier-F (Full Q28):** Big/risky work touching data, ACL/security, dependencies, offline, UI, or gate exits (`AI_TEAM_ROLE_SHEET.md:39-40`).
6. **Family Independence (No Self-Review):** No model may review, validate, audit, or challenge its own implementation. `independent-auditor` and `independent-challenger` must be from different model families than `implementation-worker` (`AI_TEAM_ROLE_SHEET.md:4`).
7. **Read-Only Reviewers & Execution Routing (Owner Rule, 2026-12-14):** Reviewers, auditors, and challengers (GPT Astra, Gemini Neon, GPT Sol) only **read and judge**. They may use read-only file viewing, but they **never run tests, scripts, or probes**. All command/test execution goes to **GPT Luna** or **agy Hydrogen** through **RUN REQUESTS**.
8. **Token-Flow Efficiency (`TOKEN-FLOW`, see `11_TOKEN_FLOW.md` — BINDING, owner 2026-12-14):** Review the whole builder flow for token use (GPT, agy, Opus) to maximize value per run with no waste — **never skip skill use, the reuse/search step, or any governance rule to save tokens**.
9. **Backups Before Kit Edits:** Always take a full copy of `auto_rag_v6_4_agent_kit` to `C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_<batch>\` before editing any kit file. Never edit `_backup_*` folders.
10. **Dangerous Scripts (Never Run Without Authorization):** Never run `poc/generator/build_golden.py`, `poc/v6_1_core_validation/run_core_harness.py`, or `build_v64_bundle.py` (without `--check`) unless explicitly authorized on a disposable synthetic copy (`KIT_USAGE_POLICY.md:25`).
