# v6.1 local synthetic benchmark results

**Run date:** 2026-12-13. **Result:** all six harness test IDs pass. **Scope:** one synthetic, shared in-memory SQLite fixture, not a product runtime, SQL Server, LanceDB, embedding or LLM benchmark.

## Environment and data

- Platform reported by Python: Windows-11-10.0.26300-SP0; CPython 3.13.14; SQLite 3.50.4; FTS5 available.
- 50,000 generated `sales` rows; 20,000 generated notes (5,000 each in public/east/west/finance partitions). Same generated values are used in both query arms.
- 80 interleaved warm repetitions per operation; time measured with `perf_counter_ns`. p50/p95 are order statistics computed by harness function `pct()`. No warm-up exclusion, cold-start, concurrency, storage I/O, OS page-cache control, model load or network measurement is represented.
- The indexed and forced-scan metric queries use exactly the same SQL predicates/data; their independently computed total matches exactly. For text, FTS5 and a forced full-table `LIKE` scan use the same scope and synthetic term; the returned top-eight IDs are asserted exactly equal. FTS tokenization/ranking and `LIKE` are different semantics generally; equality here is proven only for this fixed synthetic corpus. The comparison is not evidence of relevance quality.

## Observed results

| Test / path | p50 ms | p95 ms | Comparison / output |
|---|---:|---:|---|
| Exact account ID lookup | 0.0123 | 0.0224 | Primary key lookup; value 4,200 |
| Verified metric with composite B-tree | 0.7294 | 0.9231 | Total 170,675; query plan `SEARCH sales USING INDEX idx_sales_metric (region=? AND status=? AND day=?)` |
| Same metric, forced full scan | 5.7586 | 7.2035 | Total also 170,675; plan `SCAN sales`; scan/index time ratio 7.895× p50 and 7.804× p95 |
| FTS5 top 8 (east partition) | 3.5163 | 4.0888 | Uses FTS virtual-table index; exact IDs equal baseline |
| Same filter/term using forced scan over 20k notes | 3.1846 | 4.1808 | Plan `SCAN notes`; scan/FTS time ratio 0.906× p50 and 1.023× p95; no consistent FTS speed advantage in this fixture |

Creating `idx_sales_metric` after loading the 50k rows took 53.744 ms in this single run. An earlier development run varied materially, confirming the need for repeated controlled runs. The data is in-memory and only four synthetic predicates are represented. On-disk persistence, insert/update overhead, storage, selectivity distributions, query concurrency and rebuild costs can materially change results.

## Correctness/security checks

`CORE-CONFIG-01`, `CORE-METRIC-01`, `CORE-LEX-01`, `CORE-ACL-01`, `CORE-FRESH-01`, `CORE-PERF-01`: all pass. The config test finds Q01–Q26b in config and traceability and checks Q05/Q21/Q26b defaults. Exact ID output 4,200; a separate writer commit changes authorized balance and live read sees 5,100; deleted row is absent; a synthetic ACL table denies the revoked account before reading it; stale cache key misses after source/ACL versions increment; East search is issued only to its scope-specific FTS index while East→West request returns no rows. Both paired query answers exactly match. All paths are synthetic, and this harness demonstrates test logic, not production authorization.

Exact run artifact (including plans, row counts, test IDs, and timing warning): `poc/v6_1_core_validation/results.json`. Reproduce via `python poc/v6_1_core_validation/run_core_harness.py`. A later run may have different timing; preserve outputs by dated copies rather than overwriting this result if publishing comparisons.

## Limits and next proof

No neural model, LM Studio, GPT, LanceDB, parser, SQL Server, Windows browser host, standard-user launch/installer, offline bundle, egress sandbox or concurrent-user workload was tested. Do not extrapolate these timings to production. The next engine comparison must hold hardware, fixture, evidence, ACL, selected metric predicates, corpus/query IDs, cold/warm state, cache, model, and repetitions constant; record per-stage times and first **verified** answer. Use D14 LanceDB 0.42.1 only after exact-pin offline build/license and ACL prefilter tests. Hybrid/rerank acceptance remains held-out Recall@k/MRR/nDCG/citation plus p95 latency/no ACL regression.

