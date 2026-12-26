# v6 industry-pack extension examples

These examples show the proposed pack boundary only; they are not installed/validated executable packs. Industry terms/formulas stay outside the generic core. Each metric has a stable namespaced ID, source definition, valid-time, grain, dimensions, additive components and explicit edge handling. A global library record is a candidate until a company or pack source and test evidence are accepted.

## Contact Center / WFM (existing pack ID retained)

* Pack ID: `contact_center_wfm`; existing KPI IDs such as `SERVICE_LEVEL`, `WAPE`, `BACKLOG` remain stable in the v2.0.1 proposed patch.
* `SERVICE_LEVEL`: percentage of eligible offered contacts answered within the configured threshold, by a selected documented vendor/company variant. Numerator/denominator are aggregated before division. Voice and asynchronous messaging definitions can differ; never transfer voice assumptions blindly.
* `WAPE`: `SUM(abs(actual - forecast))/SUM(actual)` at a named staffing grain and forecast snapshot; undefined if aggregate actual is zero. Report signed bias separately. `1-WAPE` is a mathematical complement, not a universal score.
* `BACKLOG`: point-in-time state with last-value time aggregation; do not sum across dates. Query fixture illustrates daily close 2,884 vs sum of eight daily closes 13,702.
* Erlang C: voice-only single-skill model under its queue assumptions. Erlang A requires explicit patience model; Erlang B is blocking/lines; Erlang X is not computed in this pack. Chat/messaging are forecast/capacity curves, not Erlang C with a concurrency divisor.

## Retail

Example pack ID: `retail`. Stable identifiers are namespaced and versioned. A `retail.sell_through` metric can be defined as units sold divided by units available for sale over the same period, but “available” must declare whether opening inventory, receipts, transfers and returns are included. The ratio is non-additive; recompute from additive components at the target grain. Required input contract includes SKU/store/date grain, returns/void policy and a source-backed company definition. The included `poc/retail_minimal/` remains a contract fixture, not an installed pack or proof of general retail discovery.

## Banking

Example pack ID: `banking`. A `banking.net_interest_margin` concept may be encoded as net interest income divided by average interest-earning assets over a matching reporting period. The denominator’s averaging convention, consolidation scope, annualization and accounting/regulatory basis must be explicitly sourced for jurisdiction/company; do not compare banks without normalizing those choices. Formula is a non-additive ratio of period components and requires a verified date scope.

## Insurance

Example pack ID: `insurance`. A `insurance.claim_cycle_time` concept can be median elapsed time from a precisely defined first-notice event to a defined closure/payment event. Declare the event lifecycle, reopen/cancel handling, censoring policy, timezone, and whether clock time is business-hours or calendar time. A median is non-additive; do not average per-claim or interval medians to get a portfolio median.

## Pack contract (all industries)

```yaml
pack_id: retail
pack_version: 0.1.0
status: example_unverified
scope: {industry: retail, geography: null, valid_from: null, valid_to: null}
metric:
  id: retail.sell_through
  status: requires_source_and_validation
  meaning: "Units sold divided by eligible units available for sale under the selected company definition."
  expression: {op: divide, numerator: {ref: units_sold}, denominator: {ref: eligible_units_available}}
  input_contract:
    units_sold: {unit: unit, grain: [sku, store, day], additivity: additive}
    eligible_units_available: {unit: unit, grain: [sku, store, day], additivity: additive}
  result: {unit: ratio, grain: [store, period], additivity: non_additive}
  zero_denominator: undefined
  source: {kind: required_primary_or_company_definition, url: null, retrieved_at: null, excerpt: null}
  examples: []
  required_tests: [component_rollup, zero_denominator, returns_policy, scope_match, authorization]
```

Extensions can add synonyms, common business processes, diagnostic questions and dated benchmark evidence only with an explicit source and caveat. Model-generated unknown-industry packs are drafts and never silently enter the shared registry. Company definitions win only for their documented company scope and effective dates; pack/global records stay separately inspectable and reversible.
