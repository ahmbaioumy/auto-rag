WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Final re-audit of WO-B2a after fix round 2 (scope v5, sha 08ee9a18…; amendments A1-A5 at the end of the scope). READ-ONLY: edit no file in the kit or backup; python -B; delete any __pycache__ you create. Kill any probe you start (use timeouts ≤ 20 s).

Usage gate reading (PM, 2026-12-14): GPT 5h remaining 97%, weekly 60%; agy Gemini OK. Proceed.

Full original audit brief (same inputs, same 6 checks): C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\brief-B2a-audit.md — run all 6 checks again on the CURRENT files.

Round-1 findings and the worker's claimed fixes (verify each; do not trust the claim):
- F1 overflow/non-finite → now PluginInputError in all 3 plugins. Re-run the exact probes: required_agents(1e308,300,20,0.8,1800,'Voice'); evaluate(1e200,1e200,20,5,1800,'Voice'); decompose with offered/forecast_volume=1e308, aht/forecast_aht=2; analyse with rows {channel:'Email', opening_backlog:0, received:1e308, handled:0, closing_backlog:1e308}. Also try new edges (1e154-scale products, tiny denominators like 1e-320, very long lists).
- F2 cap: MAX_TRAFFIC_ERLANGS=100000, MAX_AGENTS=1000000; A=1000 → N=1015, A=10000 → N=10021 must still compute; volume 1e8 refused fast.
- F3 tests strengthened (supports_channels exact, DV-05 exact, DV-19 numeric 0.5·ln3, P5 1477.22/1195.44, bad-input probes). Mutation-test: change a value in memory (e.g. DV-05 result to 1001, supports_channels to ["WRONG"], P5 demand ×1.01, timing_residual weights to unweighted) — the tests must now FAIL.
- F4 tests no longer import yaml (stdlib manifest parser) — check it parses the real manifest correctly.
- New manifest sha256: erlang_c b4434663…a518, driver_decomposition d846f2fb…98c5, backlog_flow 3e1d1282…2dc — verify against files.

## Report (compact)
VERDICT: pass | fail
CHECKS RUN: n/total
FINDINGS (all blockers/majors; useful minors) — evidence: file:line | command output
F1..F4 STATUS: verified | not fixed (+evidence)
NEXT ACTION: one line

## Round 2 additions (verify, do not trust)
Scope v5 amendments A1–A5 (see scope file end): A1 timing_residual = weighted mean absolute deviation (cancel example offered=forecast (50,50), required (10,20), scheduled=logged_in (20,10) now flagged, residual ln2); A2 backlog chain continuity (middle row removed / reversed → identity_ok false, L1, no driver); A3 weekday-matched baseline (8-day Mon–Mon example → demand_effect 0); A4 erlang_c probe evaluate(1e-310,1e308,0,1,1e308,'Voice') → PluginInputError; A5 OPEN_ITEMS limitations. Also confirm: SPEC original lines byte-identical, addendum edited in place with no contradictory v4 formula; P5 test cites real SQL (no "..."); manifest sha256 match. Ignore the old hash values listed above; compute fresh ones.
