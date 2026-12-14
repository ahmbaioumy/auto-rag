# AI Team Roster, Activation & Team Card (`OWN-20`)

Authoritative roster, model ladders, activation flows, and token-flow rules. Supersedes conflicting model ladders in older notes; see [04_AI_TEAM.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/04_AI_TEAM.md) and [11_TOKEN_FLOW.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/11_TOKEN_FLOW.md). Installed skills (`R\.claude\skills\`) are marked `*`.

## A. Roster Table

| Role | Responsibility | Model (Primary → Fallbacks) | Required Skills (Kit + Installed`*`) | Activated When | Run Cmds? | Effort |
|---|---|---|---|---|---|---|
| **PM / final judge** | Scope WO, stamp/approval & team card; route roles; PM-last verdict (never codes/votes) | `Opus` | `autorag-team`, `prd-guardian`, `work-protocol` | All tiers (start + end) | no | medium |
| **committee: technical_reuse** | Pre-work technical, architecture & reuse-first review | `Gemini Neon` | `core-reuse-benchmark`, `generic-core-boundary`, `plugin-security`, `work-protocol` | Tier-S (2-panel) & Tier-F | no | medium |
| **committee: security_offline** | Pre-work threat, ACL/cache, license & offline/no-admin review | `GPT Sol` (`gpt-6.1-sol`) | `security-baseline`, `plugin-security`, `audit-checklist`, `differential-review*` | Tier-F (& security Tier-S) | no | medium |
| **committee: value** | Pre-work business-value, need & scope-fit review | `Claude-family` | `prd-guardian`, `audit-checklist` | Tier-S (2-panel) & Tier-F | no | medium |
| **committee: domain** | Conditional metric/grain, authority & effective-date review | `Qwen` / `Gemini Neon` | `semantic-layer`, `domain-pack-contract`, `cc-wfm-domain` (WFM only) | Tier-F (domain/semantic) | no | medium |
| **worker** | Implement 1 authorized stamped/approved slice; only role with Edit/Write | `agy gemini-4-hydrogen-medium` → `OpenCode deepseek-v4.1-flash-free` → `big-pickle` → `Go glm-5.3` → `Go deepseek-v4-pro` → `GPT gpt-6-luna` → `claude-alt sonnet` → `main sonnet` (last resort) | `work-protocol`, `config-first`, module skill + `python-testing-patterns*`, `hybrid-search-implementation*`, `python-background-jobs*` | All tiers (execution) | yes (scoped) | medium (high rd 3) |
| **validator / runner** | Run frozen pos/neg tests & commands in fresh isolated session | `fresh agy Hydrogen session` or `GPT Luna` | `test-golden`, `evaluation`, `python-testing-patterns*`, `property-based-testing*`, `llm-evaluation*`, `webapp-testing*` | Tier-S, Tier-F & RUN REQUESTS | yes | medium |
| **auditor (Tiny/Normal)** | Read-only diff/evidence/requirement & skill-compliance audit | `Gemini Neon` → `GPT gpt-6.1-sol` → `Go qwen4-max` → `agy claude-sonnet` → `claude-alt sonnet` → `Nemotron` → `main sonnet` (≠ worker family; Neon-audits-Hydrogen exception Tiny/Normal only) | `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*` | Tiny & Tier-S (combined w/ challenger on Tier-S) | no | medium (high rd 3) |
| **auditor (Big, 2 families)** | Dual-family read-only diff/evidence/requirement & `OWN-10` audit | `GPT Sol` + `Claude-family` (`agy sonnet` → `claude-alt sonnet` → `main sonnet`); swap in `Qwen` if worker is GPT/Claude | `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*` | Tier-F (post-validator) | no | medium (high rd 3) |
| **challenger** | Adversarial counterexamples, boundary, ACL & grain attacks | `GPT gpt-6-astra` → `agy claude-opus` → `claude-alt opus` → `Go kimi-k3.1-pro` → `Nemotron` | `audit-checklist`, `property-based-testing*`, `differential-review*` | Tier-S (combined) & Tier-F | no | medium (high rd 3) |
| **client_proxy** | Simulated business-value & acceptance check (never owner acceptance) | `Gemini Neon` | `prd-guardian` | Tier-F (post-challenge) | no | medium |
| **end_user_advocate** | Simulated non-tech UX walkthrough, jargon/a11y/error friction | `Gemini Neon` | `non-tech-ux`, `webapp-testing*` | Tier-F (UI/UX work) | no | medium |
| **area_manager** | Cross-workstream readiness, gate deps & residual risk before PM-last | `Claude-family` | `autorag-team`, `audit-checklist` | Tier-F (before PM-last) | no | medium |
| **chore runner** | Low-cost formatting, indexing, census & mechanical doc chores | `OpenCode free deepseek` → `Go deepseek flash` → `agy hydrogen-low` | `work-protocol` | Any tier (chores) | yes (scoped) | low |

## B. Independence Rules

- **No self-review:** No model may review, validate, audit, or challenge its own implementation.
- **Family separation:** Auditors and challengers must be from a different model family than the worker. The **Neon-audits-Hydrogen** exception applies on **Tiny/Normal** only; emergency same-family exceptions (when no other family is available) and owner exceptions must be explicitly recorded in the review record.
- **Read-only reviewers:** Reviewers, committee members, auditors, challengers, proxies, advocates, and area managers only read and judge. All command/test execution goes to the **validator/runner** (fresh agy Hydrogen or GPT Luna).

## C. TEAM CARD Template (PM Fills Per Work Order)

See [15_BRIEF_TEMPLATES.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/15_BRIEF_TEMPLATES.md) for Plan Format, Done-Proof Rule, and Tests-First (G1+).

```markdown
### TEAM CARD — <WO-ID>
- **Worker Brief Header:** Briefs use PROJECT_HQ\15_BRIEF_TEMPLATES.md
- **WO ID:** <WO-ID>
- **Tier:** <Tiny | Tier-S | Tier-F>
- **Stamp / Approval Line:** <PROJECT_HQ/WORK_ORDERS/<WO>-STAMP.md @ <commit> | Explicit PM approval line>
- **Active Members (Role → Model → Skills):**
  - PM: Opus → autorag-team, prd-guardian, work-protocol
  - Committee (if Tier-S/F): <seat → model → skills>
  - Worker: <model → skills>
  - Validator/Runner: <fresh agy Hydrogen | GPT Luna → skills>
  - Auditor(s): <model(s) → skills>
  - Challenger: <model → skills>
  - Proxy / Advocate / Area Manager (if Tier-F): <model → skills>
- **Run Order:** <e.g., committee → stamp → worker → validator → auditor+challenger → PM>
- **Stop / Escalation Points:** <missing stamp/approval; scope drift; failed test; >3 loop rounds; quota <40%; target/end-state change → owner>
- **Consumption Budget:**
  - Max runs per role: <e.g., worker=1+2 fixes, validator=2, auditor=2, challenger=1>
  - Effort: medium (high only in round 3)
  - Expected GPT / agy usage: <runs / estimated % window>
  - GPT usage-gate reading (5h / weekly remaining, agy status): <from `node scripts/launcher/quota.mjs`>
```

## D. Activation Flow Per Tier (`OWN-09` + `OWN-20`)

- **Tiny** (1 file, small, no logic/security risk): `explicit PM approval line + team card → worker → 1 auditor → PM`.
- **Tier-S** (small/use-case, no data/ACL/security/deps/offline/permissions/packaging/UI/gate exits): `2-reviewer panel (technical_reuse + value) → stamp (WORK_ORDERS/<WO>-STAMP.md + commit) + team card → worker → validator → combined auditor+challenger → PM`.
- **Tier-F** (big/risky: data, ACL/security, deps, offline, UI, or gate exits): `3–4 committee → stamp (WORK_ORDERS/<WO>-STAMP.md + commit) + team card → worker → validator → 2 auditors (2 families) → challenger → client_proxy / end_user_advocate → area_manager → PM`.

## E. Consumption Rules (`11_TOKEN_FLOW.md` — Binding)

1. **Cheapest capable model first** per the ladders above.
2. **Targeted re-audits only** (open findings with `file:line` + diff since last commit; never re-read the whole WO).
3. **Same session for fixes** (send fix briefs to the same worker session; do not spawn a new worker per round).
4. **Batch parallel runs** (independent committee votes, dual audits, and chores together in one round).
5. **Quota check before dispatch** (`node scripts/launcher/quota.mjs`; GPT requires ≥ 40% remaining in both windows).
6. **Main-account Claude last** (last resort only, after free / agy / Go / GPT / claude-alt).
7. **Max 3 loop rounds** per work order before PM/owner escalation.
8. **Medium effort by default** (high effort only in round 3).
