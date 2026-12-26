---
name: semantic-layer
description: Use when building the Auto-Builder (discover, profile, structure and meaning inference, metric synthesis, verification, calibration, consistency check, exception list) or the semantic model it produces.
---

# Semantic layer (v5 Auto-Builder)

Design: `docs/AUTO_RAG_ARCHITECTURE_v5.md` §3. Evidence: `poc/feasibility/`.

- The build needs **zero human input**. Human answers only improve the result; nothing may block chat waiting for an admin.
- Learn from value behaviour, not names:
  - grain = the smallest unique set of time + id-like columns (a continuous measure is never a key);
  - joins come from declared keys plus inclusion dependencies (values of A ⊆ unique values of B);
  - identities (`A = B + C`, `A = B + C − D`) and stored ratios (`A ≈ B / C`);
  - stock levels (`close(t) = open(t+1)`): take last/first over time, never sum.
- The LLM names items, writes descriptions and settles ties. It never decides a join, grain or additivity alone, and it never generates stored synonyms: synonyms come only from evidence (dimension-table code/name pairs, document glossaries, query-history aliases, column comments, a reviewed industry file's glossary; D15).
- Every item stores its trust level (v5.1: verified-proof, verified-admin, accepted-calibrated, inferred, low confidence, conflicting, unknown), its evidence, its confidence and its history. Only verified-proof and verified-admin items give unlabelled numbers.
- Confidence is calibrated on dev databases and scored on held-out databases. Accepted items sit above the threshold derived from `auto_build.min_precision` and are always labelled.
- Thresholds, sample sizes and limits come from `auto_build.*`. Never hardcode them.
- Consistency check: generate a typed query per metric × dimension × window, turn it into a question (separate prompt and seed), parse it back; report agreement including failures; agreeing pairs become closed-period regression cases. Never report it as accuracy.
- Exception list: only items that the data, view definitions and documents could not settle, ranked by impact; at most `auto_build.max_exception_questions`.
- `poc_data_map.yaml`, `variant_name_map.yaml` and the spike answer keys are **hidden answer keys**. Never read them inside builder code or prompts; only the evaluation harness compares against them.
- Every build or change creates a new knowledge version; nothing is edited in place.
- v6/Q09/Q18: expressions remain inert until implemented by an allowlisted typed AST evaluator with unit, grain, additivity, time/null/zero and cycle checks plus independent reference vectors. A model proposal or confidence is never correctness proof. Preserve existing metric IDs and import the separate business formula JSON only as versioned, untrusted source data until validated.
