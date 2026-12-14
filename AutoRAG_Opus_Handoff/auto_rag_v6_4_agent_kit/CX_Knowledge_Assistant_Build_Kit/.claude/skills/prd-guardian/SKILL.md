---
name: prd-guardian
description: Use before starting or finishing any gate task or product task to trace work to the v6.4 docs (G0-G10) and the PRD and stop scope creep.
---

# PRD guardian

**Companion installed skill:** `spec-to-code-compliance`.

## Gate & scope checks
0. Current route (v6.4): locate the task in `docs/V6_3_START_HERE.md` (G0–G10 stage order), `docs/V6_2_GATES_G0_G10.md`, `docs/OWNER_DECISIONS.md` (P1–P4, Q01–Q28), `docs/REUSE_MAP.md`, and `../00_OPUS_HANDOFF.md`. `docs/SPIKE_v5_AUTO_BUILD.md` is v5 history only.
1. **PRD / P1–P4 / Q01–Q28 diff-check:** map every planned or changed requirement to its exact `docs/PRD.md`, `docs/AUTO_RAG_ARCHITECTURE_v5.md`, and `docs/V6_REQUIREMENTS_TRACEABILITY.md` section; quote both in the worklog.
2. **Scope discipline:** build only what the authorized work order and its pass marks require. Anything extra goes to `docs/ideas.md`, never into product code.
3. **Domain-agnostic core (P2):** never special-case contact-center or WFM data in core; verify against held-out non-WFM evidence at each gate.

## Conflict escalation & stop criteria
- **Stop immediately** if the design, PRD, `CLAUDE.md`, or an owner decision (P1–P4, Q01–Q28) disagree or are silent on a material rule. Do not guess.
- **Escalation template:** record `CONFLICT | docs/files:lines | impacted gate/WO | blocking question for owner | safe fallback (none if safety)`.
- Before marking done, verify all non-negotiable rules in `CLAUDE.md` and `docs/PRODUCT_GAPS_2026-12-14.md` against the diff.
