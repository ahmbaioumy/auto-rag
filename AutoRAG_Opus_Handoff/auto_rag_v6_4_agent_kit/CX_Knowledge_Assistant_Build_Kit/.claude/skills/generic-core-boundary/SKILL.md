---
name: generic-core-boundary
description: Use before writing any core code, to decide whether logic belongs in the core, a domain pack, a connector or config.
---

# Generic core boundary

Decide where each piece of logic lives:

| If it... | It belongs in |
| --- | --- |
| Works for any industry (sources, entities, metrics, evidence, permissions, retrieval, analytics, lifecycle, evaluation) | Core (`engine/`) |
| Names or defines industry concepts, KPIs, synonyms, calendars, validation or diagnosis rules | Pack definitions (YAML) |
| Is industry maths or cause logic YAML cannot express (Erlang C, driver decomposition) | Pack plugin (pure Python + tests) |
| Reads a source type | Connector |
| Differs per company or deployment | Config / company profile |

- Core code uses only the core vocabulary (layer 1 in `docs/DOMAIN_PACK_CONTRACT.md`). The purity check is a word check (a test) over identifiers and string literals for pack-declared names plus a fixed domain list, minus the core vocabulary; comments and docstrings are excluded. The AST scanner version is deferred beyond G4 (D18). Time: the core knows calendar units and abstract time grains; 'half_hour' or the contact-center 'interval' are pack terms.
- The purity check is not the proof. The proof is E15: the retail test pack runs end to end with no core change.
- When the core needs a domain fact, it asks the pack through the contract (for example `pack.time_grain_seconds("Interval")`), never hardcodes it.
- Prove genericity: every core feature passes on CC_POC and CC_POC_VARIANT, and `contract_test_minimal` still loads.
- v6/Q26a: Auto-RAG is the local connector between existing sources, the independent company knowledge layer, and user-supplied interchangeable models. Source adapters and model adapters are separate capabilities. The model has no DB credential or direct source route; no training or forced migration. Industry behavior belongs in pack/data, not the generic connector.
- v6 unknown-industry rule: do not infer a company fact, formula, join, benchmark, or industry definition from a label or model confidence alone. Generate scoped candidates with provenance; verify against permitted company evidence and deterministic tests before publishing. If material meaning, source authority, grain, or permissions remain unknown, ask the approved clarification or abstain and state the gap. Keep an unverified industry pack as a clearly marked draft; never silently install it into shared knowledge.
