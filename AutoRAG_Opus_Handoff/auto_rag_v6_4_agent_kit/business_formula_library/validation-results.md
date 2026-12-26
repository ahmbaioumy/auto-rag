# Validation record — version 0.1.0

## Structural checks performed

- Parsed `formula-library.json` and `sources.json` with PowerShell `ConvertFrom-Json` after authoring.
- 120 formula records across 15 domains; all formula IDs are unique.
- 49 source records; every source ID referenced by each formula resolves to a source-register entry.
- Parsed the original ZIP's `contact_center_wfm/definitions.yaml` directly from the archive in memory using PyYAML; no extraction occurred and no archive program was run. The selected original definitions sections contain 180 KPI records, 234 standard fields, and 166 glossary entries.
- Wrote the original reference annex as JSON with the archive filename, exact internal path, SHA-256, and a visible `not_independently_validated` status. SHA-256: `f2f539aa287ad501bc6e1fbde442f76e20b7ebbdd242dfd04b704e81b61118aa`.
- Built `formula-catalog.md` from the JSON definitions and direct source URLs. Its header reports 120 entries; 15 domain headings are present.
- Built `cc-wfm-reference-catalog.md` from the annex: 180 KPI headings, 234 standard-field headings and 166 glossary headings, including the original KPI formula variants and source notes.
- Crosswalk has ten candidate mappings, all linked to current library IDs. They are explicitly not treated as semantically identical without owner review.

## Numeric example spot checks

These are arithmetic consistency checks against listed inputs and expected values, not evidence that the metric definition is appropriate or the source dataset is valid.

| Record | Calculation | Expected |
|---|---|---:|
| `WFM-005` offered workload | 100 × 180 / 1,800 | 10 Erlangs |
| `WFM-016` adherence variant | 1 − (30+10)/(500+10) | 0.92156863 |
| `BNK-001` NIM | (120−60)/3,000 | 0.02 |
| `MFG-001` OEE | 0.90 × 0.95 × 0.98 | 0.8379 |
| `SCM-006` cash conversion cycle | 60 + 30 − 30 | 60 days |
| `CX-002` NPS | 100 × (60/100 − 20/100) | 40 points |
| `FB-001` order accuracy | 480/500 | 0.96 |
| `PM-003` SPI | 90,000/80,000 | 1.125 |
| `WFM-001` WAPE stored example | (|100−90| + |200−210| + |100−100|) / (90+210+100) | 0.05 |
| `WFM-017` Erlang C probability of waiting | Erlang C at 10 Erlangs and 15 agents | 0.10204237 |
| `WFM-018` Erlang C staffing | With 10 Erlangs, AHT 180 s, threshold 20 s, target 94%, 14 agents predict 88.84% and 15 predict 94.15% | 15 agents |

All 120 stored examples were independently recalculated using a temporary whitelist of manually written calculators keyed by metric ID. The checker read only each record's ID, sample inputs and expected number; it did not read or evaluate the library formula strings. Result: 120 keyed calculators, 120 examples checked, zero mismatches, zero missing IDs, using a numeric comparison tolerance of 1e-7. The Erlang-C examples used independent factorial/exponential calculations. This tests arithmetic consistency only, not metric semantics, source authority, or input quality. The temporary checker was removed and is not part of the deliverable.

## Limits of validation

No application integration, SQL execution, retrieval test, clinical/legal/regulatory review, production-data validation, benchmark comparison, or formula-string evaluation was performed. Several formulas are proposed or source-aligned variants, not universal standards. Any domain import requires owner review of input mappings, formula variants, denominator, grain and local policy.
