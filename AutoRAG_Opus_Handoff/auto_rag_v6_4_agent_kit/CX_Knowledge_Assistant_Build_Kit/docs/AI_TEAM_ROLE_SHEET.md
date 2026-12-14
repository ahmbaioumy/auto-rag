# AI Team Role Sheet & 2-Tier Review Process (2026-12-14)

> **Scope:** Build-time governance roles for `CX_Knowledge_Assistant_Build_Kit`. Installed project skills (`C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\`) are marked `*`.  
> **Family independence rule:** `independent-auditor` and `independent-challenger` must be from different model families than `implementation-worker`.

---

## 1. Role Sheet

| Role | Responsibility | Gates | Inputs | Outputs | Skills (kit + installed`*`) | Model (ladder) |
|---|---|---|---|---|---|---|
| **PM / Orchestrator** | Scope work order/hash, route roles, authorize 1 worker, record PM-last recommendation (never codes or votes) | G0–G10 | Owner decisions, evidence | Work order, handoff, PM-last rec | `autorag-team`, `prd-guardian`, `work-protocol` | **Claude Opus** (manager) |
| **Committee (2–4 panel)** | Private unanimous yes/no on frozen pre-work packet (tech/reuse, value, ±security) | G0–G10 pre-work | Frozen work order + hashes | Unanimous votes + citations | `core-reuse-benchmark`, `security-baseline`, `audit-checklist` | **Gemini Neon** (tech/reuse) + **GPT Sol** (security) + **Claude-family** (value) (+ **Qwen / Gemini Neon** domain) |
| **architecture-lead** | Minimal connector/knowledge/model/pack design, data flow, rollback | G0, G1, G3, G6 | Need, ADRs, constraints | Architecture + acceptance criteria | `generic-core-boundary`, `config-first`, `knowledge-lifecycle`, `desktop-cross-platform` | **GPT Sol** or **Gemini Neon** |
| **reuse-researcher** | Local-first + public pinned-commit code/license/fit search (web tools) | G0, G1, G6 | Need, local tree, vetted queries | Reuse matrix, SHA/license/gap | `core-reuse-benchmark`, `plugin-security`, `work-protocol` | **Gemini Neon** or **GPT Sol** (web-enabled) |
| **business-domain-analyst** | Metric/field definitions, grain, authority, effective dates, fanout | G1–G3, G5, G10 | Approved fixtures, specs | Glossary, grain/authority rules | `semantic-layer`, `domain-pack-contract`, `cc-wfm-domain` (WFM only) | **Qwen** or **Gemini Neon** |
| **security-supply-chain-reviewer** | Threat, ACL/cache, license, CVE, offline/no-admin review (web tools) | G0, G1, G3, G5, G9–G10 | Frozen scope, SBOM, deps | Severity findings + blockers | `security-baseline`, `plugin-security`, `audit-checklist`, `differential-review*` | **GPT Sol** or **Claude Sonnet** (web-enabled) |
| **implementation-worker** | Implement 1 authorized hash-bound slice; only role with Edit/Write | G0–G10 | Authorized work order/hash | Scoped diff, cmd logs, rollback | `work-protocol`, `config-first`, module skill + `python-testing-patterns*`, `hybrid-search-implementation*`, `python-background-jobs*` | **agy gemini-4-hydrogen-medium → OpenCode deepseek-v4.1-flash-free → big-pickle → Go glm-5.3 → Go deepseek-v4-pro → GPT gpt-6-luna → claude-alt sonnet → main sonnet** (last resort) |
| **test-validator** | Run frozen pos/neg tests in clean isolated copy (Bash, non-author) | G0–G10 | Work order, test plan, clean copy | Raw cmds/outputs, coverage | `test-golden`, `evaluation`, `python-testing-patterns*`, `property-based-testing*`, `llm-evaluation*`, `webapp-testing*` | **fresh agy Hydrogen session** or **GPT Luna** (≠ worker) |
| **independent-auditor** | Read-only findings-first diff/hash/evidence/requirement audit (absorbs deprecated `senior-rag-auditor`) | All WO (G0–G10) | Exact diff, hashes, test logs | Findings + residual risks | `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*` | Tiny/Normal: **Gemini Neon → GPT gpt-6.1-sol → Go qwen4-max → agy claude-sonnet → claude-alt sonnet → Nemotron → main sonnet** (≠ worker family; Neon-audits-Hydrogen Tiny/Normal only); Big: **GPT Sol + Claude-family** (swap Qwen if worker is GPT/Claude) |
| **independent-challenger** | Adversarial counterexamples, assumption/ACL/grain/freshness attacks | All WO (G0–G10) | Claimed result, diff, evidence | Reproducible counterexamples | `audit-checklist`, `property-based-testing*`, `differential-review*` | **GPT gpt-6-astra → agy claude-opus → claude-alt opus → Go kimi-k3.1-pro → Nemotron** |
| **client-proxy** | Simulated business-value & acceptance check (diagnostic only; never replaces owner) | G2, G4, G7–G8 (all WO in Tier-F) | Sanitized user-need card | Simulated benefit/no-build check | `prd-guardian` | **Gemini Neon** (simulated, never owner acceptance) |
| **end-user-advocate** | Simulated non-tech task walkthrough, jargon/a11y/error friction | G8 (all WO in Tier-F) | Frozen UI/workflow | Task steps, failure/time targets | `non-tech-ux`, `webapp-testing*` | **Gemini Neon** (simulated, never owner acceptance) |
| **area-manager** | Cross-workstream readiness, gate deps, residual risk before PM-last | G10 (all WO in Tier-F) | Full post-challenge/proxy record | Advance/hold/rework rec | `autorag-team`, `audit-checklist` | **Claude-family** (≠ worker) |
| **chore runner** | Low-cost formatting, indexing, census & mechanical doc chores | Any (mechanical chores) | Scoped chore brief | Clean formatting/census diff | `work-protocol` | **OpenCode free deepseek → Go deepseek flash → agy hydrogen-low** |
| **pm-gate-verifier** | Optional read-only structural sequence/hash completeness check | Optional (any) | Frozen JSON record | Structural omissions only | `audit-checklist` (mostly automated by `check_review_record.py`) | **Skip (use script)** or **Qwen** |

*(Note: `senior-rag-auditor.md` is deprecated and merged into `independent-auditor`. If `implementation-worker` escalates to `claude-alt/main Sonnet`, Claude Sonnet/Opus are disqualified from auditing/challenging that task.)*

---

## 2. Two-Tier Review Process

- **Tier-S (Small / Low-Risk / Use-Case Tasks — 5 AI steps) — ACTIVE per `OWN-09` (`docs/OWNER_DECISIONS.md:11`, 2026-12-14):**  
  - *Governance status:* Approved by the product owner (`OWN-09`), narrowing `Q28` for Tier-S small/use-case tasks only.  
  - *Scope:* Small/use-case tasks whose `risk_dimensions` do **not** touch `data`, `ACL/security`, `dependencies`, `offline`, `permissions`, `packaging`, `UI`, or gate exits (`docs/V6_2_REVIEW_PROTOCOL.md:24`, `tools/check_review_record.py:15`, `:67`).  
  - *Flow (5 AI steps):* **2-reviewer panel** (`technical_reuse` + `value`) → **PM stamp + team card** (`OWN-20`) → **1 Worker** → **1 Validator** (isolated Bash) → **1 Combined Auditor+Challenger** (different model family) → **PM-last** (skip `end_user_advocate` on non-UI tasks; fold `client_proxy` + `area_manager` into PM-last/committee value check).  
  - *Checker status:* `tools/check_review_record.py` supports the Tier-S sequence (`FINAL_STEPS_S`, `tier: S`) since setup batch 2026-12-14; structural validity is never approval.
- **Tiny (`OWN-20`):** 1 file, small, no logic/security risk: **explicit PM approval line + team card** → **1 Worker** → **1 Auditor** → **PM**.
- **Tier-F (Full Q28 — Binding for Big/Risky Work: data, ACL/security, dependencies, offline, UI, or gate exits):**  
  - *Flow:* **3–4 reviewer committee** (`technical_reuse` + `value` + `security_offline` + optional `domain`) → **PM stamp + team card** (`OWN-20`) → **1 Worker** → **1 Validator** → **2 Auditors (2 families)** → **Challenger** → **Client Proxy** + **End-User Advocate** (UI) → **Area Manager** → **PM-last**.

---

## 3. Human-Only Gates (Cannot Be Filled by Any Model)

- **G8 Usability Study (`V6_2_GATES_G0_G10.md:15`):** Task completion/time/error study with **actual target users** before acceptance. `end-user-advocate` and `client-proxy` are explicitly simulated-only (`V6_2_TEAM_PLAYBOOK.md:35`) and never substitute for real user proof.
- **G10 3-Stage Pilot Acceptance (`V6_2_GATES_G0_G10.md:17,19,23`):** Owner sign-off and real pilot user acceptance per P4 stage ((1) WFM team pilot, (2) contact center, (3) whole company).
