# Cross-industry business formula library

Version 0.1.0 · draft for owner review · offline, standalone and non-executable

This folder contains a reusable metric/formula catalog, an offline human-readable catalog, source register, scope checklist, and a separate reference annex copied from the existing Contact Center/WFM domain pack. The library itself is inert JSON: it records formulas as mathematical notation and defines no execution engine.

## HISTORICAL / NON-AUTHORITATIVE: CC/WFM reference annex

`cc-wfm-reference-annex.json` and `cc-wfm-reference-catalog.md` are a frozen copy of the Contact Center/WFM pack **v2.0** taken from `auto_Ragv5.zip`. The authoritative pack is `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml` **v2.0.1**. Do not import formulas, targets or benchmarks from the annex without checking them against v2.0.1. Known stale items in the annex and catalog:

- Erlang C is shown with chat/video concurrency scaling and video support; v2.0.1 narrows Erlang C to voice only (`plugins/SPEC.md`).
- `FORECAST_ACCURACY` is shown as 100% minus WAPE; v2.0.1 notes WAPE is undefined at zero actuals and the result may be negative.
- Benchmark `B10` (WAPE) carries a MAPE-derived target/benchmark; v2.0.1 does not treat MAPE ranges as WAPE targets.
- The annex hash (`source_archive_sha256`) points at `auto_Ragv5.zip`, which is not in this kit, so the hash cannot be re-verified here.
- The catalog renders formulas for only 12 of the 180 KPIs (recounted: 12 KPI sections contain a `Formula:` line); the annex JSON holds formulas for all 180, so the catalog under-reports.
- `cc-wfm-crosswalk.json` mapping WFM-013 points at the answered-only service-level variant, which the pack advises against as a main KPI.

## Files

- `formula-library.json` — editable cross-industry formulas with meanings, input definitions, units, grain, aggregation, safeguards, variants, evidence status, sources, and arithmetic examples.
- `formula-catalog.md` — browseable, no-code catalog for business owners.
- `sources.json` — direct source register with evidence notes.
- `coverage-and-limitations.md` — declared industry scope and explicit omissions.
- `update-and-import.md` — offline editing, versioning, merge precedence, import mapping and rollback procedure.
- `cc-wfm-reference-annex.json` — separate copy of the pack's original CC/WFM KPI and standard-field data; no executable plugin code is copied.
- `cc-wfm-reference-catalog.md` — browseable rendering of the original KPIs, formula variants, fields and glossary.
- `cc-wfm-crosswalk.json` — ten tentative ID mappings from common original CC/WFM KPIs to library definitions, each with semantic review cautions.
- `validation-results.md` — structural and arithmetic checks performed for this release.

No file in this folder changes the `auto_RAG` application or its original ZIP.
