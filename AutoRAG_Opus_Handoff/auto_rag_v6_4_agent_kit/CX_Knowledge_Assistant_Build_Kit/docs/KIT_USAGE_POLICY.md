# KIT USAGE POLICY

## Precedence

1. Current session/work order/tool permissions and owner authorization.
2. `00_OPUS_HANDOFF.md` and the active v6.4 clauses in outer/inner `CLAUDE.md`, `AGENTS.md`, `CONTEXT.md`.
3. `docs/OWNER_DECISIONS.md`: P1–P4 (2026-12-14) and current Q01–Q28/Q26a/b; these supersede conflicting older wording.
4. `docs/V6_3_START_HERE.md` (active v6.4 G0–G10 despite inherited filename), current v6.4 research delta, current ADR/specs/contracts, and current config schema.
5. Readiness reports, test assets and research are evidence with explicit limits; generated indexes/manifests are inventory, not requirements.
6. Anything explicitly marked superseded/history, old v5/v6.1/v6.2/v6.3 instructions, or frozen provenance is historical only.

## Build from

- ALLOWED BUILD-RULE: active handoff, owner principles, active guide, current review/gate rules and applicable skill/profile procedures. Skills describe process; they do not grant tool permissions. Use current role constraints and one authorized worker only.
- ALLOWED SPEC: current PRD, ADRs, architecture, contracts, threat model, evaluation, schema and accepted owner choices, after checking all conflicts against P1–P4.
- RESTRICTED PRODUCT-ASSET: `config/` may inform generic defaults only when conforming to P1–P3. Domain packs may be loaded behind the generic contract; `contact_center_wfm` is the first use case/test pack, never a core special case (P2).
- RESTRICTED TEST-ASSET: use synthetic fixtures/goldens/checkers only for their named tests and gate. They establish package or synthetic behavior, not production/runtime behavior.
- RESTRICTED REFERENCE: use to compare approaches or trace provenance; verify source, version, license, offline closure and applicability before reuse.

## Restrictions and write-capable files

- P1: runtime must be 100% offline, with no external APIs. Human-staged downloads outside runtime remain allowed under owner policy. P2: domain-agnostic core. P3: scheduled per-source refresh is required; schedule fields/config do not prove an executing scheduler. P4: rollout G10 separately for WFM team, contact center, whole company; each needs named users/exit criteria and real acceptance.
- WFM definitions/plugins are restricted to the WFM pack and its tests. Contract-test pack is synthetic contract validation only.
- `business_formula_library/cc-wfm-reference-annex.json`, `cc-wfm-reference-catalog.md`, and crosswalk are explicitly stale/restricted; use only after checking active v2.0.1 definitions and plugin spec. Do not use as authoritative domain truth.
- POC SQL loaders and generators, mock site, discovery probe, golden builder, validators/checkers/harnesses/tests, pack validators, and release builders can execute code, create or mutate files/databases, or produce artifacts. Read first; never run unless the exact work order authorizes it, using a disposable synthetic copy. `build_v64_bundle.py` writes generated index/manifest/archive and temp extraction; `--check` is the non-writing mode per handoff.
- Historical files and provenance ZIPs: cite for lineage/regression context only; never build product behavior from them. Do not execute historical bundle builders.

## Conflicts / PM decisions

- Resolved precedence conflict: P1 supersedes private-LAN runtime model, one-shot public-site import, and external GPT comparison: `docs/OWNER_DECISIONS.md:7`; older retained Q/D/architecture wording is history. Enforce offline.
- Resolved scope conflict: P2 excludes WFM-specific core/defaults: `docs/OWNER_DECISIONS.md:8`; WFM pack is test/use case only.
- Requirement/evidence gap (not an alternate decision): P3 requires scheduled per-source refresh, but implementation is not present/proven: `docs/OWNER_DECISIONS.md:9`, `docs/V6_3_START_HERE.md:7`, `00_OPUS_HANDOFF.md:38`. Gate at G5; no scheduler claim.
- Owner decision still needed before each P4 stage: pilot user names and exit criteria are TBD: `docs/V6_3_START_HERE.md:82`.
- Explicitly stale WFM collateral is documented, not an unresolved conflict: `business_formula_library/README.md:9-16`; active definitions are pack v2.0.1 and annex v2.0 is non-authoritative.
- No unresolved file-to-file decision conflict was identified after applying the stated precedence. If a future implementation finds one, record exact paths/lines and hold the affected decision for PM/owner resolution.
