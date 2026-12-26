---
name: test-golden
description: Use when writing tests, golden checks, UAT scripts or the bake-off.
---

# Golden testing

**Companion installed skills:** `python-testing-patterns`, `property-based-testing`, `llm-evaluation`.

## Golden & tolerance rules
1. **Golden answers:** `poc/golden/golden_questions.csv` (from `reference_sql.sql` on `CC_POC`). Never edit golden outputs to make a failing test pass.
2. **Numeric tolerance schema:** compare numeric outputs against expected values using the explicitly declared `abs_tol` / `rel_tol` per metric (never silent rounding or relaxed assertions).
3. **Root-cause tests:** planted cause must rank first at the required claim level and cite exact numbers.
4. **Negative-control matrix:** cover B1 (no invented numbers), B2 (ACL refusal), B3 (clarify), B4 (mixed sources), plus deleted-record refusal, stale-watermark refusal, and revoked-ACL denial.

## Variant parity & anti-gaming
5. **Variant parity (not implemented yet):** must eventually provide a runner executing every golden question against both `CC_POC` (`reference_sql.sql`) and `CC_POC_VARIANT` (`reference_sql_variant.sql`) and asserting identical answers within declared tolerance. Existing runnable unit suite: `python -B -m unittest discover -s tests`.
6. **Anti-gaming check:** verify tests fail on injected wrong numbers, stale epochs, or bypassed ACLs; never assert only on mock-only paths when real fixtures exist.
7. **POC regeneration & UAT:** to change POC data, edit `poc/generator/generate_poc_data.py`, rerun it and `build_golden.py` (when authorized), and record UAT results in `docs/uat-results.md` with date, build, pass/fail, and evidence.
