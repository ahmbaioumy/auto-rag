---
name: domain-pack-contract
description: Use when loading, validating, versioning or changing a domain pack or its plugins.
---

# Domain pack contract

**Companion installed skills:** `spec-to-code-compliance`, `python-testing-patterns`.  
Source: `docs/DOMAIN_PACK_CONTRACT.md`.

## Concrete D-01–D-08 checklist (`docs/DOMAIN_PACK_CONTRACT.md:110-117`)
1. **Pack structure:** `manifest.yaml` + `definitions.yaml` + `plugins/` (imported from local files only).
2. **D-01–D-02 (`manifest.yaml`):** required keys, parseable version and `core_contract`, **core-version compatibility** (`core_contract` includes the running core version), declared plugin entry points, and SHA-256 hashes (pack refused on failure).
3. **D-03 (formula allowlist):** every KPI formula uses only declared standard fields and allowed functions (KPI disabled on failure).
4. **D-04 (active variant):** every `active_variant` exists in `formula_variants` (pack refused on failure).
5. **D-05 (reference vectors):** every plugin imports and passes its `plugins/SPEC.md` reference vectors (plugin & checks disabled on failure).
6. **D-06 (glossary references):** glossary terms point to existing KPI IDs (warning on failure); per-language names optional.
7. **D-07 (minimal-pack end-to-end on `RETAIL_MIN`):** `contract_test_minimal` loads in the same core build and executes end to end on `RETAIL_MIN` (pack load, semantic mapping, metric resolution, calculation, evidence, answer composition, evaluation E15; build fails on failure). Minimal-pack CI command: `not implemented yet (later gate)`.
8. **D-08 (purity word check):** scan core for domain-specific terms (build fails; AST scanner deferred beyond G4, D18).

## Versioning & negative tests
9. **Semver MAJOR demotion test:** test that a MAJOR pack version upgrade demotes affected semantic mappings to `unverified`.
10. **Pure-function I/O negative test:** verify plugins perform zero file/network/env I/O and reject any plugin that imports I/O modules.
11. Changing pack formulas or rules is a product-owner decision recorded in the worklog.
