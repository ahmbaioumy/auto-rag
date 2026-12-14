# AI Team, Model Ladder, and Review Process

> **Authoritative Roster & Team Card (`OWN-20`):** See [14_AI_TEAM_ROSTER.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/14_AI_TEAM_ROSTER.md) for the full 14-row roster, exact model ladders, TEAM CARD template, Tiny/Tier-S/Tier-F activation flows, and token consumption rules.
> Kit reference: [AI_TEAM_ROLE_SHEET.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/AI_TEAM_ROLE_SHEET.md).

## Role Summary

| Role | Responsibility | Model Ladder Entry | Skills (kit + installed`*`) |
|---|---|---|---|
| **PM / Orchestrator** | Scope WO/hash, route roles, authorize 1 worker, record PM-last rec (never codes/votes) | Claude Opus (manager) | `autorag-team`, `prd-guardian`, `work-protocol` |
| **Committee (2–4 panel)** | Private unanimous yes/no on frozen pre-work packet (tech/reuse, value, ±security) | Gemini Neon + GPT Sol + Qwen (2–4 distinct) | `core-reuse-benchmark`, `security-baseline`, `audit-checklist` |
| **architecture-lead** | Minimal connector/knowledge/model/pack design, data flow, rollback | GPT Sol or Gemini Neon | `generic-core-boundary`, `config-first`, `knowledge-lifecycle`, `desktop-cross-platform` |
| **reuse-researcher** | Local-first + public pinned-commit code/license/fit search (web tools) | Gemini Neon or GPT Sol | `core-reuse-benchmark`, `plugin-security`, `work-protocol` |
| **business-domain-analyst** | Metric/field definitions, grain, authority, effective dates, fanout | Qwen or Gemini Neon | `semantic-layer`, `domain-pack-contract`, `cc-wfm-domain` (WFM only) |
| **security-supply-chain-reviewer** | Threat, ACL/cache, license, CVE, offline/no-admin review (web tools) | GPT Sol or Claude Sonnet | `security-baseline`, `plugin-security`, `audit-checklist`, `differential-review*` |
| **implementation-worker** | Implement 1 authorized hash-bound slice; only role with Edit/Write | Gemini Hydrogen → DeepSeek free → GLM/DeepSeek-pro → GPT Luna → claude-alt/main Sonnet | `work-protocol`, `config-first`, module skill + `python-testing-patterns*`, `hybrid-search-implementation*`, `python-background-jobs*` |
| **test-validator** | Run frozen pos/neg tests in clean isolated copy (Bash, non-author) | DeepSeek-pro or GPT Luna (≠ worker) | `test-golden`, `evaluation`, `python-testing-patterns*`, `property-based-testing*`, `llm-evaluation*`, `webapp-testing*` |
| **independent-auditor** | Read-only findings-first diff/hash/evidence/requirement audit (absorbs deprecated `senior-rag-auditor`) | GPT Sol / Qwen / Gemini Neon / Claude Sonnet (≠ worker family) | `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*` |
| **independent-challenger** | Adversarial counterexamples, assumption/ACL/grain/freshness attacks | GPT Astra / Kimi (or Claude Opus if non-PM & worker ≠ Claude) | `audit-checklist`, `property-based-testing*`, `differential-review*` |
| **client-proxy** | Simulated business-value & acceptance check (diagnostic only; never replaces owner) | Qwen or Gemini Neon | `prd-guardian` |
| **end-user-advocate** | Simulated non-tech task walkthrough, jargon/a11y/error friction | Qwen or GPT Sol | `non-tech-ux`, `webapp-testing*` |
| **area-manager** | Cross-workstream readiness, gate deps, residual risk before PM-last | Claude Sonnet or GPT Sol (≠ worker) | `autorag-team`, `audit-checklist` |
| **pm-gate-verifier** | Optional read-only structural sequence/hash completeness check | Skip (use `check_review_record.py`) or Qwen | `audit-checklist` |

## Model Ladder, Execution Routing & Family Independence

- **Worker escalation ladder:** `Gemini Hydrogen → DeepSeek free → GLM / DeepSeek-pro → GPT Luna → claude-alt / main Sonnet` (Sonnet main account is last resort).
- **Family independence rule:** `independent-auditor` and `independent-challenger` must be from different model families than `implementation-worker`. If `implementation-worker` escalates to `claude-alt/main Sonnet`, Claude Sonnet/Opus are disqualified from auditing or challenging that task.
- **Read-only reviewers & RUN REQUESTS (Owner Rule, 2026-12-14):** Reviewers, auditors, and challengers (GPT Astra, Gemini Neon, GPT Sol) only **read and judge**. They may use read-only file viewing, but never run tests, scripts, or probes. All command/test execution goes to **GPT Luna** or **agy Hydrogen** via **RUN REQUESTS**.
- **Token-flow rules (`11_TOKEN_FLOW.md`, BINDING — owner 2026-12-14):** concrete rules for GPT, agy and Claude runs without waste; never skip skills, reuse/search or governance rules to save tokens.

## Two-Tier Review Process (`OWN-09`, 2026-12-14)

- **Tier-S (Small / Use-Case Tasks — 5 AI steps):** Active per `OWN-09` for tasks NOT touching `data`, `ACL/security`, `dependencies`, `offline`, `permissions`, `packaging`, `UI`, or gate exits. Flow: 2-reviewer panel (`technical_reuse` + `value`) → PM handoff → 1 Worker → 1 Validator → 1 Combined Auditor+Challenger (different model family) → PM-last. *`tools/check_review_record.py` now validates Tier-S (`tier: S`): exactly 2 reviewers, events `need_value, reuse_search, security_review, committee, authorization, worker, validator, auditor_challenger, pm_last`; records also need `skills_required`/`skills_applied`/`sources_used` and an `own10_check` (setup batch 2026-12-14).*
- **Tier-F (Full Q28 — Big/Risky Work):** Binding for data, ACL/security, dependencies, offline, UI, or gate exits. Flow: 3–4 reviewer committee → PM handoff → 1 Worker → 1 Validator → separate Auditor + Challenger → Client Proxy + End-User Advocate (UI) → Area Manager → PM-last.

## K2 Team Record (`WO-K2`)
- Scope committee: A Gemini Neon, B GPT Sol, C Claude Sonnet (all approved v4). Worker/fixer/validator: agy Hydrogen (fresh session for the validator). Auditors: GPT Sol, Claude Sonnet; Gemini Neon re-audit via the emergency same-family exception (no other family was available). Challenger, client_proxy, area_manager not run.
- **OWN-10:** the app is run by a non-technical admin; auditors check for hard-coded values and settings without an admin edit path (`own10_check` in review records).

## Human-Only Gates (Cannot Be Filled by Any Model)

- **G8 Usability Study:** Task completion/time/error study with actual target users (`end-user-advocate` and `client-proxy` are simulated-only).
- **G10 3-Stage Pilot Acceptance:** Product owner sign-off and real pilot user acceptance per P4 stage (WFM team → contact center → whole company).
