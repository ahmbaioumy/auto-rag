# Offline editing, update, import and rollback

## No-code editing workflow

1. Make a copy of `formula-library.json` and increment `version` (patch for wording/source corrections, minor for additive records, major for incompatible schema changes).
2. Open the copy in a local text editor that preserves UTF-8 JSON, or open `formula-catalog.md` to look up the stable formula ID and meaning. Edit an existing record or copy one as a template. Do not reuse IDs; use the domain prefix and next number.
3. Update the record's formula, inputs, unit, grain, aggregation rule, safeguards, variant, example and evidence status together. Add a new source record to `sources.json` with its direct URL and a note stating exactly what the source supports.
4. Use evidence status carefully: `source_defined` for a formula directly specified by the source; `source_aligned` for a familiar definition whose exact operational parameters still depend on local policy; `proposed_operational_definition` for a practical candidate not prescribed as a universal standard; and scope-specific labels where rules or measurement boundaries are specialized.
5. Rebuild the human-readable catalog using the same ID and source links, then use an offline JSON validator (PowerShell `Get-Content -Raw | ConvertFrom-Json` or Python's standard-library `json.tool`) and review all changed examples by hand.
6. Keep the change as a candidate until a domain owner approves the metric definition, source, denominator, grain and local mapping. Maintain an explicit owner/date/review note in the importing system.

No code or network access is needed to edit or read these files. Formula strings are inert documentation; do not treat this JSON as executable SQL, Python or a privileged application configuration.

## Import mapping for a semantic model

This library is a source for candidate definitions. For a model following the source ZIP's `docs/DOMAIN_PACK_CONTRACT.md`, map reviewed records into that model's `standard_fields` and `kpis` structures: map inputs to approved standard-field IDs, copy unit/grain/additivity semantics into the pack's definitions, retain formula variants, mark one owner-approved active variant, and include source/provenance metadata. The JSON formula strings here are symbolic; they are not guaranteed to comply with the pack's inert arithmetic DSL. Translate and validate formulas against the target contract before import.

Suggested resolution precedence for local deployment: explicit owner-approved local override → reviewed imported domain pack → this general library → model-generated suggestion. Record the origin and version for every imported or overridden definition. Do not silently replace owner decisions during a library update.

## Rollback

Before import, save the current library/package and target semantic pack as a dated, read-only backup. Import into a staging copy, compare IDs and definitions, and retain the prior approved version. If review or validation fails, restore the saved version and remove the candidate import; do not overwrite the only known-good copy. A rollback restores data definitions and mappings, not changes to the application itself.

## Source pack compatibility note

The accompanying CC/WFM annex was copied from `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml` in the source ZIP, with its SHA-256 recorded inside the annex. It is preserved as an original reference, not re-certified here. Its exact field IDs, expression conventions, variants and validation rules should be reviewed against the source pack contract before any import. This package does not include or run archive scripts, plugins, or application code.
