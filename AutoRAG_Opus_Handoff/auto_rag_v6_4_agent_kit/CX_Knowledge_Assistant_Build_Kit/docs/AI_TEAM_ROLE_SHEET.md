# AI Team Role Sheet & 2-Tier Review Process (2026-12-14)

> **Scope:** Build-time governance roles for `CX_Knowledge_Assistant_Build_Kit`. Installed project skills (`C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\`) are marked `*`.  
> **Family independence rule:** `independent-auditor` and `independent-challenger` must be from different model families than `implementation-worker`.

---

## 1. Role Sheet

| Role | Responsibility | Gates | Inputs | Outputs | Skills (kit + installed`*`) | Model (ladder) |
|---|---|---|---|---|---|---|
| **PM / Orchestrator** | Scope work order/hash, route roles, authorize 1 worker, record PM-last recommendation (never codes or votes) | G0–G10 | Owner decisions, evidence | Work order, handoff, PM-last rec | `autorag-team`, `prd-guardian`, `work-protocol` | **Claude Opus** (manager) |
| **Committee (2–4 panel)** | Private unanimous yes/no on frozen pre-work packet (tech/reuse, value, ±security) | G0–G10 pre-work | Frozen work order + hashes | Unanimous votes + citations | `core-reuse-benchmark`, `security-baseline`, `audit-checklist` | **Gemini Neon + GPT Sol + Qwen** (2–4 distinct) |
| **architecture-lead** | Minimal connector/knowledge/model/pack design, data flow, rollback | G0, G1, G3, G6 | Need, ADRs, constraints | Architecture + acceptance criteria | `generic-core-boundary`, `config-first`, `knowledge-lifecycle`, `desktop-cross-platform` | **GPT Sol** or **Gemini Neon** |
| **reuse-researcher** | Local-first + public pinned-commit code/license/fit search (web tools) | G0, G1, G6 | Need, local tree, vetted queries | Reuse matrix, SHA/license/gap | `core-reuse-benchmark`, `plugin-security`, `work-protocol` | **Gemini Neon** or **GPT Sol** (web-enabled) |
| **business-domain-analyst** | Metric/field definitions, grain, authority, effective dates, fanout | G1–G3, G5, G10 | Approved fixtures, specs | Glossary, grain/authority rules | `semantic-layer`, `domain-pack-contract`, `cc-wfm-domain` (WFM only) | **Qwen** or **Gemini Neon** |
| **security-supply-chain-reviewer** | Threat, ACL/cache, license, CVE, offline/no-admin review (web tools) | G0, G1, G3, G5, G9–G10 | Frozen scope, SBOM, deps | Severity findings + blockers | `security-baseline`, `plugin-security`, `audit-checklist`, `differential-review*` | **GPT Sol** or **Claude Sonnet** (web-enabled) |
| **implementation-worker** | Implement 1 authorized hash-bound slice; only role with Edit/Write | G0–G10 | Authorized work order/hash | Scoped diff, cmd logs, rollback | `work-protocol`, `config-first`, module skill + `python-testing-patterns*`, `hybrid-search-implementation*`, `python-background-jobs*` | **Gemini Hydrogen → DeepSeek free → GLM/DeepSeek-pro → GPT Luna → claude-alt/main Sonnet** |
| **test-validator** | Run frozen pos/neg tests in clean isolated copy (Bash, non-author) | G0–G10 | Work order, test plan, clean copy | Raw cmds/outputs, coverage | `test-golden`, `evaluation`, `python-testing-patterns*`, `property-based-testing*`, `llm-evaluation*`, `webapp-testing*` | **DeepSeek-pro** or **GPT Luna** (≠ worker) |
| **independent-auditor** | Read-only findings-first diff/hash/evidence/requirement audit (absorbs deprecated `senior-rag-auditor`) | All WO (G0–G10) | Exact diff, hashes, test logs | Findings + residual risks | `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*` | **GPT Sol / Qwen / Gemini Neon / Claude Sonnet** (≠ worker family) |
| **independent-challenger** | Adversarial counterexamples, assumption/ACL/grain/freshness attacks | All WO (G0–G10) | Claimed result, diff, evidence | Reproducible counterexamples | `audit-checklist`, `property-based-testing*`, `differential-review*` | **GPT Astra / Kimi** (or **Claude Opus** if non-PM & worker ≠ Claude) |
| **client-proxy** | Simulated business-value & acceptance check (diagnostic only; never replaces owner) | G2, G4, G7–G8 (all WO in Tier-F) | Sanitized user-need card | Simulated benefit/no-build check | `prd-guardian` | **Qwen** or **Gemini Neon** |
| **end-user-advocate** | Simulated non-tech task walkthrough, jargon/a11y/error friction | G8 (all WO in Tier-F) | Frozen UI/workflow | Task steps, failure/time targets | `non-tech-ux`, `webapp-testing*` | **Qwen** or **GPT Sol** |
| **area-manager** | Cross-workstream readiness, gate deps, residual risk before PM-last | G10 (all WO in Tier-F) | Full post-challenge/proxy record | Advance/hold/rework rec | `autorag-team`, `audit-checklist` | **Claude Sonnet** or **GPT Sol** (≠ worker) |
| **pm-gate-verifier** | Optional read-only structural sequence/hash completeness check | Optional (any) | Frozen JSON record | Structural omissions only | `audit-checklist` (mostly automated by `check_review_record.py`) | **Skip (use script)** or **Qwen** |

*(Note: `senior-rag-auditor.md` is deprecated and merged into `independent-auditor`. If `implementation-worker` escalates to `claude-alt/main Sonnet`, Claude Sonnet/Opus are disqualified from auditing/challenging that task.)*

---

## 2. Two-Tier Review Process

- **Tier-S (Small / Low-Risk / Use-Case Tasks — 5 AI steps) — ACTIVE per `OWN-09` (`docs/OWNER_DECISIONS.md:11`, 2026-12-14):**  
  - *Governance status:* Approved by the product owner (`OWN-09`), narrowing `Q28` for Tier-S small/use-case tasks only.  
  - *Scope:* Small/use-case tasks whose `risk_dimensions` do **not** touch `data`, `ACL/security`, `dependencies`, `offline`, `permissions`, `packaging`, `UI`, or gate exits (`docs/V6_2_REVIEW_PROTOCOL.md:24`, `tools/check_review_record.py:15`, `:67`).  
  - *Flow (5 AI steps):* **2-reviewer panel** (`technical_reuse` + `value`) → PM handoff → **1 Worker** → **1 Validator** (isolated Bash) → **1 Combined Auditor+Challenger** (different model family, read-only) → **PM-last** (skip `end_user_advocate` on non-UI tasks; fold `client_proxy` + `area_manager` into PM-last/committee value check).  
  - *Checker status (manual PM check required):* `tools/check_review_record.py:12,242` (`FINAL_STEPS`) does **not yet support** the Tier-S sequence. Until a later code work order updates `tools/check_review_record.py` to accept the `OWN-09` Tier-S sequence, **Tier-S records are checked manually by the PM**.

- **Tier-F (Full Q28 — Binding for Big/Risky Work: data, ACL/security, dependencies, offline, UI, or gate exits):**  
  - *Flow:* **3–4 reviewer committee** (`technical_reuse`, `value`, `security_offline`) → PM handoff → **1 Worker** → **1 Validator** → separate **Auditor** + **Challenger** → **Client Proxy** + **End-User Advocate** (UI) → **Area Manager** → **PM-last**.

---

## 3. Human-Only Gates (Cannot Be Filled by Any Model)

- **G8 Usability Study (`V6_2_GATES_G0_G10.md:15`):** Task completion/time/error study with **actual target users** before acceptance. `end-user-advocate` and `client-proxy` are explicitly simulated-only (`V6_2_TEAM_PLAYBOOK.md:35`) and never substitute for real user proof.
- **G10 3-Stage Pilot Acceptance (`V6_2_GATES_G0_G10.md:17,19,23`):** Owner sign-off and real pilot user acceptance per P4 stage ((1) WFM team pilot, (2) contact center, (3) whole company).
