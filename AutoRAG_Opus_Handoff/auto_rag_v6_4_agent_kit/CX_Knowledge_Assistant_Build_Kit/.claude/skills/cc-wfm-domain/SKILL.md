---
name: cc-wfm-domain
description: Use when working on Contact Center/WFM pack content - KPIs, WFM calculations, plugins, calendar, glossary.
---

Before applying this domain skill, consult the project [AI Agent Skills Guide](../../../AutoRAG_Agent_Skills.md) for trigger/evidence checks and the [preimplementation research reference](../../../AutoRAG_Preimplementation_Reference.md) for upstream/source provenance. This package supplies CC/WFM task instructions; it does not prove a model performed the checks.

# Contact center and WFM domain

- This is PACK content. Source of truth: `domain/packs/contact_center_wfm/definitions.yaml` and its plugins. Nothing here may be coded into `engine/`.
- Source of truth for formulas: Never invent a formula; if one is missing, add it to the pack (with the product owner's approval).
- Ratios: SUM numerator / SUM denominator over the period. Never average interval percentages.
- Service level: always use the company's `active_variant`, and state threshold and variant with the result.
- Erlang C for required agents: see `wfm_methods.erlang_c`. **Voice only.** Never apply Erlang C to chat, messaging or email, and never use a concurrency shortcut as a queueing model for them (the pack marks it `industry_practice_not_used_by_engine`; `docs/DIAGNOSTIC_VALIDATION.md`).
- Shrinkage, adherence, conformance and occupancy are different things; use the pack definitions.
- Calendar: time zone and weekend from the pack; respect `app.today_override` in tests.
- Arabic and English terms in the data: match via the pack's reviewed glossary synonyms (questions are English only in v1, D5).
- Check results against `poc/golden/reference_sql.sql` before trusting your own SQL.
