# Company profile specification (profile format 1.0)

**Precedence:** ranks below `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md`. In v5 the profile is stored as the knowledge layer's files (`KNOWLEDGE_LAYER_SPEC.md` §3); this file defines its content, lifecycle and integrity rules.

**Status:** specification v3.2, updated for v5 (not implemented). The company profile is everything the system learns about one company's data: the result of the **automatic build** (business profile, discovery, verification) and the optional edits an admin makes later. There is no interview and no required approval step. The generic core and the domain pack stay the same; the profile is rebuilt per company.

## 1. What a profile contains

| Section | Content | Notes |
| --- | --- | --- |
| `profile` | id, company name, profile format version, profile version, created and updated times, created by | Profile version increases with every approved change |
| `domain_pack` | pack id, pack version, pack manifest hash | Profile refuses to load with a different pack MAJOR version |
| `sources` | One entry per connector: id, type, display name, **secret reference** (not the secret), allow-listed host, selected objects | Credentials live only in the secrets store |
| `facts` | Source table, grain (dimension keys + time grain), time column, completeness (`complete` or `sample`), watermark column | Used by the semantic query planner |
| `mappings` | Column → pack standard field (when a pack is active), with trust level, evidence and, where an admin edited it, the edit reference | v5: items at every trust level may feed numbers under the labelling rules (`AUTO_RAG_ARCHITECTURE_v5.md` §7); each item records `owner: system | admin` |
| `relationships` | From, to, join columns, cardinality, trust level, evidence, edit reference | Ambiguous paths use the evidence-based default, labelled; an admin choice, if given, is recorded and kept |
| `metric_overrides` | Active formula variant per KPI, company targets, thresholds | Never changes pack formulas, only choices and targets |
| `glossary` | Company terms and synonyms (English, Arabic) mapped to pack entities, members or KPIs | For example "Prestige" → queue member Q01 |
| `trust` | Current trust state of every mapping, relationship and glossary item | Derived from approvals and validations |
| `approvals` | Append-only change history (automatic builds and admin edits): item, old value, new value, old and new trust level, who (`system` or an admin), when, reason | Never edited, only appended. Not a required step: it records what happened |
| `roles` | Role names, scope dimension, scoped members, admin rights | No user passwords. Users and their password hashes live in the engine's local user store (`auth.method: local`, D13) or in the company users table (`sql_table`), never in the profile |
| `refresh` | Schedule, scopes, retries, full-reconciliation cadence | |
| `plugins` | Approved plugin ids, versions and hashes | See `PLUGIN_SECURITY_MODEL.md` |
| `evaluation` | Last results per category (E1-E20) with knowledge version and date | Summary only; full reports stay in the evaluation history |

## 2. What a profile never contains

Credentials, passwords, tokens, session cookies, source data rows, sample values, document text, chat history, or customer identifiers. Exports are checked for these before writing (test CP-05).

## 3. Lifecycle

| Action | How | Rules |
| --- | --- | --- |
| Create | The automatic build (business profile, discovery, profiling, verification) produces profile version 1 with no human step | Every item carries its trust level and evidence; items are `owner: system`. An admin may edit any item afterwards; edited items become `owner: admin` and a refresh never overwrites them (`KNOWLEDGE_LAYER_SPEC.md` §3, K8). If the data later contradicts an admin edit, a conflict is raised |
| Change | Every automatic refresh or admin edit creates a new profile version | Previous versions kept (`knowledge.versions_to_keep`) |
| Export | Admin clicks Export: one file containing the profile JSON, its SHA-256 checksum and an Ed25519 signature (see 3a) | Credentials and data excluded; secret references kept as names only |
| Import | Admin imports the file on another installation | Signature verified against a trusted installation key, then checksum; pack id and MAJOR version must match; every source needs new credentials; all mappings drop one level to `high-confidence inference` until a re-validation run passes against the new source |
| Upgrade (pack MINOR/PATCH) | Re-validate; switch if evaluation gates pass | Automatic |
| Upgrade (pack MAJOR) | Impact list; affected items drop to the level the evidence supports and are labelled until re-proven | Automatic; admin edits are kept and checked for conflicts |
| Roll back | Choose an earlier profile version | Knowledge version built from it must pass gates before going live |

## 3a. Integrity vs authenticity

**Deferred beyond gate G4 (architect decision D18):** HMAC protection of local stores and Ed25519 signing of exports are specified here but are built when the profile export and import feature is built. Until then nothing in the proof gates depends on them, and tests CP-02 (export and import), CP-04, CP-08 and CP-09 wait for that feature.

| Mechanism | Protects against | Does not protect against |
| --- | --- | --- |
| SHA-256 checksum | Accidental corruption (bad copy, truncated file) | Deliberate change: anyone can edit the file and recompute the checksum |
| HMAC-SHA256 with a key in the OS key store | Changes to files stored on this installation (local profile versions, plugin approvals, evaluation records) | Moving files to another installation (the key never leaves this machine) |
| Ed25519 digital signature | Changes to exported files, and proves which installation exported them | A stolen private key (mitigated by the OS key store) |

**Simplest secure design, fully offline:**
1. At install, each installation creates an Ed25519 key pair; the private key goes into the OS key store; the public key and its short fingerprint are shown on the About screen.
2. Local stores (profile versions, approvals, plugin approved hashes) are protected with HMAC-SHA256 using a separate key from the OS key store; a mismatch is a red alert and the item is treated as untrusted.
3. Export = profile JSON + SHA-256 + Ed25519 signature + exporter's public key.
4. Import: the admin compares the exporter's fingerprint (read aloud or from a printed sheet) and approves it once; it is stored as a trusted key. Unknown or untrusted keys are refused. No internet, no certificate authority.
5. Library: Python `cryptography` (Ed25519, HMAC; offline, permissive licence).

v3.1 said "signed file (profile JSON + SHA-256)". That was wrong: a checksum is not a signature. Corrected here.

## 4. File layout (example, abbreviated)

```yaml
profile: {id: poc-telecom-cc, company: POC Telecom Contact Center, format: "1.0", version: 12}
domain_pack: {id: contact_center_wfm, version: 1.2.0, manifest_sha256: "..."}
sources:
  - {id: src_acd, type: sqlserver, name: "CC_POC", secret_ref: "secret://src_acd", host: "127.0.0.1", objects: [fact_queue_interval, dim_queue]}
facts:
  - {table: fact_queue_interval, grain: [Queue, half_hour], time_column: interval_start, completeness: complete, watermark: interval_start}
  - {table: fact_interaction, grain: [Contact], completeness: sample}
mappings:
  - {column: fact_queue_interval.offered, field: offered, trust: verified, evidence: ["name match", "sum check vs report"], approval: A-0007}
relationships:
  - {from: fact_wfm_interval.skill_code, to: dim_queue.wfm_skill_code, cardinality: one_to_one, trust: verified, approval: A-0011}
metric_overrides: {SERVICE_LEVEL: {variant: SL_STD}, targets: {Q01: {SERVICE_LEVEL: "90/15"}}}
glossary:
  - {term: Prestige, synonyms_ar: [بريستيج], refers_to: {dimension: Queue, member: Q01}, trust: verified}
roles:
  - {name: email_team, scope_dimension: Queue, members: [Q07], admin: false}
approvals:
  - {id: A-0007, item: "mapping fact_queue_interval.offered", from: inferred, to: verified, by: admin, at: "2026-12-20T10:02:00+04:00"}
evaluation: {knowledge_version: 31, results: {E6: pass, E7: pass, E8: "5/5", E16: pass}}
```

## 5. Tests

| ID | Test | Pass when |
| --- | --- | --- |
| CP-01 | Build the POC profile automatically (no pack, no approval file) | Scored against the spike answer key by the evaluation harness only (A1); `poc_data_map.yaml` is a partial dev key and is never given to the builder |
| CP-02 | Export, then import on a clean install pointing to the same CC_POC database with new credentials | Loads; mappings re-validated; golden answers identical |
| CP-03 | Import a profile built for a different pack MAJOR version | Refused |
| CP-04 | Edit an exported file and recompute its SHA-256 | Refused (signature invalid) |
| CP-08 | Import a correctly signed file from an untrusted installation key | Refused until the admin approves the fingerprint |
| CP-09 | Edit a local approval record on disk | Detected (HMAC mismatch); item untrusted; alert |
| CP-05 | Scan an export for passwords, tokens, sample values and notes text | None found |
| CP-06 | Roll back to an earlier profile version | Answers match that version's evaluation results |
| CP-07 | Approval history | Append-only; edits to past entries refused |
