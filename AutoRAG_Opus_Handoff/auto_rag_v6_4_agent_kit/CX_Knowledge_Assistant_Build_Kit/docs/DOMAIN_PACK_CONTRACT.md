# Domain pack contract (core contract 1.1)

**Precedence:** ranks below `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md`.

A domain pack gives the generic core extra industry knowledge. The core loads any pack that passes this contract, with no change to core code. Contact Center/WFM (`domain/packs/contact_center_wfm/`) is the first pack.

**v5 change: packs are optional accelerators.** The Auto-Builder (`AUTO_RAG_ARCHITECTURE_v5.md` §3) builds a working semantic model with **no pack**. When a pack is active it:

- maps the auto-discovered items to its standard fields;
- adds named KPIs, formula variants, synonyms and specialist plugins;
- counts as one more corroboration signal for confidence (§3.6).

A pack never removes or blocks generic knowledge. Every core test must also pass with no pack loaded.

**Draft packs from a build.** When `auto_build.allow_pack_draft_export` is on, the admin can export the generic, learned parts of a finished build as a draft pack: names, synonyms, metric formulas, identities and validation rules. Data, company values and company terms (layer 3) are never exported. A draft pack follows this contract and is marked `status: draft` until a reviewer approves it.

## 1. Vocabulary layers

Four separate vocabularies. Each word belongs to exactly one layer; the core may use only layer 1.

| Layer | Owner | Examples | Where it lives |
| --- | --- | --- | --- |
| 1. Generic structural primitives | Core | source, object, column, entity, dimension, member, fact, grain, measure, additivity, metric, ratio, relationship, cardinality, join path, time grain, calendar units (second, minute, hour, day, week, month, year), baseline, target, driver, evidence, trust level, role, scope, document, chunk | `engine/` |
| 2. Domain terminology | Domain pack | queue, skill, agent, channel, AHT, SLA, ASA, Erlang, half_hour, shrinkage, adherence | `domain/packs/<pack>/` |
| 3. Company terminology | Company profile | Prestige, "Consumer AR", local queue nicknames, Arabic synonyms | Profile glossary |
| 4. Connector metadata | Connectors | table and column names (`ACD_HH_STATS`, `CALLS_OFF`), SQL types, file names, URLs | Discovery snapshot |

Time: the core knows calendar units and the abstract idea of a time grain with a length in seconds. A pack declares its own named grains (`time_grains`, for example `half_hour: {seconds: 1800}`); the word "interval" in the contact-center sense is a pack term. Generic programming words that happen to overlap (for example a Python `timedelta` or SQL `INTERVAL` keyword) are not domain usage.

### Core-purity check (D-08)

- **Word list** = every name declared by the active pack (entities, time grains, KPI ids and names, standard fields, glossary terms, channel names) plus a fixed domain list (queue, agent, erlang, aht, asa, sla, occupancy, adherence, shrinkage, wfm), **minus** the layer 1 vocabulary.
- **Scope:** identifiers and string literals in `engine/`. **v5.5 (D18):** the check runs now as a cheap word check (a test); the full scanner that parses `engine/` with the Python AST is deferred beyond gate G4 and built later. Comments, docstrings and test fixtures are excluded to avoid false positives; a reviewer still reads them.
- **Matching:** whole tokens after splitting snake_case and camelCase (so `interval_seconds` → `interval`, `seconds`; generic words are allowed).
- **Allow-list file** for justified exceptions, each with a reason; reviewed at every gate.
- The check is necessary but not sufficient: the behavioural proof is E15 (a different pack runs end to end).

## 2. Folder layout

```
domain/packs/<pack_id>/
  manifest.yaml        identity, version, core compatibility, files, plugins, golden tests
  definitions.yaml     vocabulary and rules (data)
  plugins/             executable logic (code) + SPEC.md + tests
```

## 3. manifest.yaml (required keys)

| Key | Meaning |
| --- | --- |
| `id` | Unique, lower case, no spaces |
| `version` | Semantic version. MAJOR = breaks saved data maps or metric ids; MINOR = adds; PATCH = fixes |
| `core_contract` | Range of core contract versions supported, for example `">=1.0 <2.0"` |
| `languages` | UI and data languages |
| `files.definitions` | Path to definitions |
| `plugins` | List of `{id, kind, version, entry, sha256, dependencies, timeout_ms, memory_mb, supports_channels}`; see `PLUGIN_SECURITY_MODEL.md` |
| `golden_tests` | Paths to the pack's golden questions, reference SQL, plugin vectors, expected data map |
| `requires_standard_fields_minimum` | Fields a KPI needs before it can be activated |

## 4. definitions.yaml (sections)

| Section | Required | Meaning |
| --- | --- | --- |
| `pack` | yes | id, name, version |
| `standard_fields` | yes | Pack vocabulary that company columns are mapped to: unit, grain, meaning, **additivity** (`additive`, `semi_additive:<avg/first/last>`, `non_additive[:rule]`) used by the query planner |
| `time_grains` | yes (may be empty) | Named time grains with length in seconds and roll-up targets |
| `entities` | yes | Each entity mapped to a core primitive: `dimension`, `time_grain`, `fact`, `event_entity` |
| `relationships` | yes | Links between entities, including links without SQL keys and time overlap |
| `validation_rules` | yes | Data rules with severity `error` or `warning` |
| `kpis` | yes | id, name, unit, direction, formula or `formula_variants` + `active_variant`. A name per data language is optional (for example `name_ar` when the data has Arabic text; the CC pack has it, the minimal test pack does not). Optional (pack 2.0): `applies_to`, `additivity`, `source`, `name_ar_confidence`, `where` (row filter, e.g. `offered > 0`), `notes`. Loaders must ignore unknown optional keys and must always read the **active variant**, never a bare `.formula`, when variants exist. |
| `glossary` | yes | Terms and synonyms in each data language |
| `calendar` | yes | Time zone, week start, weekend, holidays, relative-date meanings |
| `diagnosis` | optional | Triggers, baseline, ordered checks referencing plugins, ranking, answer template |
| `channels`, `activity_groups`, `wfm_methods` | pack-specific | Allowed; the core ignores sections it does not know, except to display them |
| `answer_rules` | yes | Number formatting and display rules |

**Formula language:** formulas use only the pack's standard field names, arithmetic, `SUM`, `AVG`, `MAX`, `MIN`, `ABS` and the documented ratio rule (sum numerator and denominator before dividing). Anything more complex is a plugin.

## 5. Plugin interface

```python
# kind: calculation
def required_agents(volume: float, aht_sec: float, threshold_sec: float, target_sl: float,
                    interval_sec: int, channel: str) -> dict: ...
# returns {agents, traffic_erlangs, service_level, asa_sec, p_wait, occupancy, model}
# wfm.erlang_c supports channel = "Voice" only; any other channel raises UnsupportedModelError.

# kind: diagnostic
def decompose(window: dict) -> dict: ...
# returns {utilisation: {volume, aht, planning_gap, attendance_gap, total, timing_residual},
#          per_interval, sla_impact, material, claim_level}

# kind: diagnostic (email, complaints)
def analyse(days: list[dict], baseline_days: list[dict]) -> dict: ...
# returns {demand_effect, capacity_effect, net_flow_by_day, identity_ok, claim_level}
```

The reference for these signatures and output names is `domain/packs/<pack>/plugins/SPEC.md` (CC/WFM pack: `domain/packs/contact_center_wfm/plugins/SPEC.md`). Diagnosis checks in `definitions.yaml` point at output fields by dotted path (for example `utilisation.volume`).

Rules for plugins:
- Pure functions: no database, file, network or model access. The core passes data in. **Enforcement is not by convention:** plugins run out of process, hash-pinned and approved, with timeouts and memory limits (`docs/PLUGIN_SECURITY_MODEL.md`).
- Deterministic: same input, same output.
- Inputs validated; bad input raises `PluginInputError`; unsupported cases raise `UnsupportedModelError` (never a number).
- Every plugin has unit tests using the reference vectors in `plugins/SPEC.md`.

## 6. Validation when a pack loads

| Test | Check | Result if failed |
| --- | --- | --- |
| D-01 | Manifest has all required keys; version and `core_contract` parse | Pack refused |
| D-02 | `core_contract` includes the running core version | Pack refused |
| D-03 | Every KPI formula uses only declared standard fields and allowed functions | KPI disabled, admin told why |
| D-04 | Every `active_variant` exists in `formula_variants` | Pack refused |
| D-05 | Every plugin entry imports and passes its reference vectors | Plugin disabled; diagnosis checks using it disabled |
| D-06 | Glossary terms point to existing KPI ids | Warning |
| D-07 | The minimal test pack (`contract_test_minimal`) loads in the same core build **and executes end to end on `RETAIL_MIN`**: pack load, semantic mapping, metric resolution, calculation, evidence, answer composition, evaluation (E15) | Build fails (core is not generic) |
| D-08 | Core-purity check (section 1) | Build fails |
| D-09 | Every standard field declares additivity; every named time grain has seconds and roll-up targets | Pack refused |
| D-10 | Every plugin declares `supports_channels` (or equivalent applicability) and refuses unsupported inputs | Plugin disabled |

## 7. Versioning and upgrades

- The company profile records the pack id and version it was built with.
- MINOR or PATCH upgrade: load, re-run evaluation; switch only if gates pass.
- MAJOR upgrade: the Knowledge Lifecycle Manager lists affected mappings and metrics; affected items drop to unverified and are re-proven automatically by the next refresh (an admin-owned item is never overwritten).
- Packs are imported from a file (100% local); never downloaded.

## 8. Contact Center/WFM: generic primitive or pack-specific?

| Concept | Where | Why |
| --- | --- | --- |
| Day, week, month | Core calendar units | Every industry has calendars |
| Half-hour "interval" | Pack time grain (`time_grains.half_hour`, 1,800 s) | The word and the length are contact-center conventions |
| Queue, skill, channel | Pack entities (core sees dimensions) | Contact-center words |
| Agent | Pack entity (core sees a dimension) | Industry-specific role |
| Forecast vs actual | Core analytical operation "compare to plan"; pack names the fields | Plans exist in many industries |
| AHT, SLA, ASA, occupancy, adherence, abandonment | Pack KPIs | Contact-center definitions |
| Target vs actual, baseline comparison, ranking | Core analytical operations | Generic |
| Erlang C, staffing requirement | Pack plugin (voice only) | Queueing maths specific to the domain; invalid for chat concurrency and messaging |
| Root-cause ranking framework | Core | Generic evidence ranking |
| Driver decomposition, backlog flow | Pack plugins | Domain cause models |
| Arabic terminology | Pack glossary; Arabic normalisation in core | Language handling is generic, terms are not |
