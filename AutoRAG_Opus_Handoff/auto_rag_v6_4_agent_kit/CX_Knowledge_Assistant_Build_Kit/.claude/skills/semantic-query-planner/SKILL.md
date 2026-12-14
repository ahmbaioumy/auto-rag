---
name: semantic-query-planner
description: "Use when building or changing anything that turns metrics into queries: grain, joins, aggregation, drill-across, plan certificates."
---

# Semantic query planner

Source: `docs/SEMANTIC_QUERY_PLANNER.md`.

- Never join two facts at row level. Aggregate each fact to the target grain, then join results on conformed dimension keys (drill-across).
- Join paths follow many-to-one edges only; many-to-many needs a declared bridge with an allocation rule, otherwise refuse.
- Respect additivity: semi-additive measures use their time rule (last, first, avg); non-additive measures are never summed; ratios are sum(numerator)/sum(denominator) at the target grain.
- Never answer at a finer grain than the source. Never combine sample facts with complete facts as totals.
- Ambiguous path (R9) = pick the default by evidence (query-history frequency, then shortest path through proven keys), label it, show both values if they differ, and queue the question in the exception list (never block on the admin); missing path = refuse and name the link.
- Every numeric answer carries a plan certificate.
- Also: same filter context on both sides of a ratio (R13); coverage check for missing time buckets (R14); one version of versioned facts (R15); as-of attribution for changing dimensions (R16); member-specific parameters not silently combined (R17); partial periods never reported as met or missed (R18); ratio of sums by default, distinct counts recomputed, empty is not zero (R19).
- Measured traps on POC data: naive agent join gives 17,880 offered instead of 1,192; average of interval SL gives 76.1% instead of 64.4%; summed closing backlog gives 13,702 instead of 2,884. Tests QP-01 to QP-18 (`docs/SEMANTIC_QUERY_PLANNER.md` §5) must catch all of them, including the R13-R19 fixtures.
