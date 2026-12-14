# KIT FILE MAP

Kit inventory (updated 2026-12-14, setup-final-fix: now 248 files after adding the 8 `docs/contracts/*` files and `tests/test_review_record_tiers.py`): 237 files mapped as of 2026-12-14 before this map and KIT_USAGE_POLICY.md were added; kit had 239 (grouping avoided except package-level contents represented by the archive file itself).

## Counts by status

| Status | Files |
|---|---:|
| ALLOWED | 54 |
| HISTORICAL | 42 |
| RESTRICTED | 152 |

## Counts by use type

| Use type | Files |
|---|---:|
| BUILD-RULE | 70 |
| HISTORY | 42 |
| PRODUCT-ASSET | 16 |
| REFERENCE | 46 |
| SPEC | 33 |
| TEST-ASSET | 41 |

## File map (grouped by folder)
| `00_OPUS_HANDOFF.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `AGENTS.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `AutoRAG_Agent_Skills.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `AutoRAG_Knowledge_Layer_Refresh_Research.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `AutoRAG_Preimplementation_Reference.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `build_v61_bundle.py` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `build_v62_bundle.py` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `build_v63_bundle.py` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `build_v64_bundle.py` | Release inventory/checker or repository housekeeping file | Detects package drift and supports reproducible release checking | Read/check only when authorized; release generation from outer root | BUILD-RULE | RESTRICTED | Builder writes index, manifest, archive, and temp extraction; never run without work-order authorization |
| `CLAUDE.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CONTEXT.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `INDEX.md` | Release inventory/checker or repository housekeeping file | Detects package drift and supports reproducible release checking | Read/check only when authorized; release generation from outer root | BUILD-RULE | RESTRICTED | Builder writes index, manifest, archive, and temp extraction; never run without work-order authorization |
| `MANIFEST.sha256` | Release inventory/checker or repository housekeeping file | Detects package drift and supports reproducible release checking | Read/check only when authorized; release generation from outer root | BUILD-RULE | RESTRICTED | Builder writes index, manifest, archive, and temp extraction; never run without work-order authorization |
| `README.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `SOURCE_BASELINE.txt` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `V6_3_BASELINE.txt` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `V6_4_BASELINE.txt` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |

### 
business_formula_library

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `business_formula_library/cc-wfm-crosswalk.json` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/cc-wfm-reference-annex.json` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/cc-wfm-reference-catalog.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/coverage-and-limitations.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/formula-catalog.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/formula-library.json` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/README.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/sources.json` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/update-and-import.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `business_formula_library/validation-results.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.gitignore` | Release inventory/checker or repository housekeeping file | Detects package drift and supports reproducible release checking | Read/check only when authorized; release generation from outer root | BUILD-RULE | RESTRICTED | Builder writes index, manifest, archive, and temp extraction; never run without work-order authorization |
| `CX_Knowledge_Assistant_Build_Kit/AGENTS.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/AutoRAG_Agent_Skills.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/AutoRAG_Knowledge_Layer_Refresh_Research.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/AutoRAG_Preimplementation_Reference.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/CHANGELOG.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/CLAUDE.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/CONTEXT.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/HANDOFF_PROMPT.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/README.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\agents

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/architecture-lead.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/area-manager.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/business-domain-analyst.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/client-proxy.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/end-user-advocate.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/implementation-worker.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/independent-auditor.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/independent-challenger.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/pm-gate-verifier.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/reuse-researcher.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/security-supply-chain-reviewer.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/senior-rag-auditor.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/.claude/agents/test-validator.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\audit-checklist

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/audit-checklist/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\autorag-team

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/autorag-team/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\cc-wfm-domain

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/cc-wfm-domain/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\config-first

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/config-first/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\core-reuse-benchmark

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/core-reuse-benchmark/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\desktop-cross-platform

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/desktop-cross-platform/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\diagnosis-engine

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/diagnosis-engine/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\domain-pack-contract

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/domain-pack-contract/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\evaluation

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/evaluation/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\generic-core-boundary

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/generic-core-boundary/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\knowledge-lifecycle

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/knowledge-lifecycle/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\local-llm-ops

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/local-llm-ops/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\non-tech-ux

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/non-tech-ux/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\plugin-security

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/plugin-security/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\prd-guardian

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/prd-guardian/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\rag-pipeline

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/rag-pipeline/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\security-baseline

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/security-baseline/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\semantic-layer

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/semantic-layer/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\semantic-query-planner

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/semantic-query-planner/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\sqlserver-readonly

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/sqlserver-readonly/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\test-golden

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/test-golden/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\web-reader-local

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/web-reader-local/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\.claude\skills\work-protocol

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/.claude/skills/work-protocol/SKILL.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\audit

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_EXTERNAL_CHECKLIST.json` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_EXTERNAL_CHECKLIST.sha256` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_GATE_MODULE_CROSSWALK.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_OWNER_ADAPTATIONS.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_READINESS_LEDGER.json` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_READINESS_REPORT.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_RESEARCH_COMPARISON.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/audit/V6_3_UPSTREAM_SOURCE_TRACE.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\config

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/config/default.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/config/strings.en.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/config/v6-defaults.json` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/config/v6_1-core-defaults.json` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |

### 
CX_Knowledge_Assistant_Build_Kit\config\profiles

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/config/profiles/poc_test.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/config/profiles/spike.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |

### 
CX_Knowledge_Assistant_Build_Kit\docs

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/CHECKS.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/ENFORCEMENT.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/contracts/TRACEABILITY.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | WO-K2 core design contract (built; final checks deferred to the HQ full re-audit); apply P1–P4 and OWN-10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-001-tech-stack.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-002-auto-rag-stack.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-003-reuse-and-licences.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-004-v6-connector-boundary-and-deployment.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-005-v6-1-core-retrieval-and-model-adapter.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-006-v6-2-build-time-team-and-gates.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-007-v6-3-readiness-audit-and-handoff.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/ADR-008-upstream-source-trace-recommendations.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/AI_TEAM_ROLE_SHEET.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/docs/ARCHITECTURE.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/AUTO_RAG_ARCHITECTURE_v5.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/backlog.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/COMPANY_PROFILE_SPEC.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/DIAGNOSTIC_VALIDATION.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/DOMAIN_PACK_CONTRACT.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/EVALUATION.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/FINAL_REVIEW_v3.1.1.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/ideas.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/KEY_AGENT_BRIEF.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/KIT_FILE_MAP.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/KIT_USAGE_POLICY.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/KNOWLEDGE_LAYER_SPEC.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/OPEN_ITEMS.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/PHASE_0_EXECUTION_PLAN.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/PLAN_B_SPIKE_SPEC.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/PLUGIN_SECURITY_MODEL.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/PRD.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/PRODUCT_GAPS_2026-12-14.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/REVIEW-v3.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/SEMANTIC_QUERY_PLANNER.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/SPIKE_v5_AUTO_BUILD.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/THREAT_MODEL.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/uat-results.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_BENCHMARK_RESULTS.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_CORE_ARCHITECTURE_AND_RESEARCH.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_GPT_LOCAL_BENCHMARK.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_PHASE_BENCHMARK_PROTOCOLS.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_REUSE_AND_BENCHMARK_MATRIX.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_ROW_REFERENCE_INDEX.md` | Release inventory/checker or repository housekeeping file | Detects package drift and supports reproducible release checking | Read/check only when authorized; release generation from outer root | BUILD-RULE | RESTRICTED | Builder writes index, manifest, archive, and temp extraction; never run without work-order authorization |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_1_UI_FLOW.html` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Defines authoritative G0–G10 stage gates, test families, and exit criteria | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4, OWN-09..19, and v6.4 handoff precedence; embedded old v6.1/v6.2 clauses are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_MODULE_STAFFING.md` | Agent role, skill procedure, work-order or review protocol asset | Assigns module staffing cards and role boundaries | Apply when staffing authorized build-time work orders | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4, OWN-09..19, and v6.4 handoff precedence; embedded old v6.1/v6.2 clauses are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_REVIEW_PROTOCOL.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Defines active Q28 review chain, voting, and independence rules | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4, OWN-09..19, and v6.4 handoff precedence; embedded old v6.1/v6.2 clauses are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_REVIEW_RECORD_SCHEMA.json` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded by V6_3_REVIEW_RECORD_SCHEMA.json; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_ROLE_CATALOG.md` | Agent role, skill procedure, work-order or review protocol asset | Summarizes active review roles and tool boundaries | Apply when assigning review roles on work orders | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4, OWN-09..19, and v6.4 handoff precedence; embedded old v6.1/v6.2 clauses are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_SAMPLE_REVIEW_ROUND.md` | Supporting evidence or reference | Illustrative worked dissent/rework example only | Consult as structural example; never treat as real review evidence | REFERENCE | RESTRICTED | Illustrative worked example only; validate against active review protocol and current owner decisions |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_SKILL_GAP_AUDIT.md` | Supporting evidence or reference | Records inherited 22 skills + manual skill audit evidence | Consult alongside V6_SKILL_INVOCATION_MATRIX.md | REFERENCE | RESTRICTED | Supporting skill audit evidence only; validate against V6_SKILL_INVOCATION_MATRIX.md |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_TEAM_PLAYBOOK.md` | Agent role, skill procedure, work-order or review protocol asset | Defines build-time team playbook and role isolation | Apply when orchestrating authorized build-time work orders | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4, OWN-09..19, and v6.4 handoff precedence; embedded old v6.1/v6.2 clauses are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_2_WORK_ORDER_TEMPLATE.json` | Agent role, skill procedure, work-order or review protocol asset | Provides canonical work-order JSON structure | Apply when drafting authorized work orders | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4, OWN-09..19, and v6.4 handoff precedence; embedded old v6.1/v6.2 clauses are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_3_REVIEW_RECORD_SCHEMA.json` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md` | Current workflow, precedence, owner decisions, gates, or build-time procedure | Keeps implementation scoped, reviewed, offline, and evidence-gated | Apply before each work order and at named gate | BUILD-RULE | ALLOWED | Follow 2026-12-14 P1–P4 and v6.4 handoff precedence; embedded old sections are history |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_ARCHITECTURE_AND_RESEARCH.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_CONTRADICTION_AND_GAP_REGISTER.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_INDEPENDENT_REVIEW.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_INDUSTRY_EXTENSION_EXAMPLES.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_PROOF_RESULTS.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_REQUIREMENTS_TRACEABILITY.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_RESEARCH_REGISTER.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_ROADMAP_AND_OPEN_GAPS.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/docs/worklog.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\docs\audit

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/01_Executive_Architecture_Assessment.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/02_PRD_Gap_Analysis.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/03_Architecture_Review.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/04_RAG_Technical_Assessment.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/05_Risk_Register.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/06_Revised_Development_Roadmap.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/07_Final_Verdict.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/08_Gatekeeper_Review_v5.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/09_Condition_Closeout_v5_1.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |

### 
CX_Knowledge_Assistant_Build_Kit\docs\audit\v6_sonnet

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/01_Executive_Architecture_Assessment.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/02_PRD_Gap_Analysis.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/03_Architecture_Review.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/04_RAG_Technical_Assessment.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/05_Risk_Register.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/06_Revised_Development_Roadmap.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v6_sonnet/07_Final_Verdict.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |

### 
CX_Knowledge_Assistant_Build_Kit\docs\audit\v7

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v7/STAMP_AUDIT.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `CX_Knowledge_Assistant_Build_Kit/docs/audit/v7/STAMP_REAUDIT.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |

### 
CX_Knowledge_Assistant_Build_Kit\docs\design

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/design/CX_Knowledge_Assistant_Mockup.html` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\docs\diagrams

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/diagrams/app_layout.png` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/diagrams/architecture.png` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/diagrams/auto_rag_v5.mmd` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/diagrams/auto_rag_v5.png` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/diagrams/engine_internals.png` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/diagrams/generic_core.png` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\docs\history

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/history/HANDOFF_PROMPT_v6_1.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |

### 
CX_Knowledge_Assistant_Build_Kit\docs\research

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/research/OPEN_SOURCE_LANDSCAPE.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |
| `CX_Knowledge_Assistant_Build_Kit/docs/research/PROVEN_KNOWLEDGE_LAYER_PATTERNS.md` | Product requirements, architecture, contract, security, or design specification | Defines product behavior, boundaries, and testable gates | Build modules and acceptance criteria from current v6.4 spec plus owner overlay | SPEC | ALLOWED | Where legacy v5/v6 text conflicts, apply P1–P4, Q01–Q28 latest clarifications and active guide |
| `CX_Knowledge_Assistant_Build_Kit/docs/research/RESEARCH_KNOWLEDGE_BASE.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\docs\reviews

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/docs/reviews/AUTO_RAG_v4_Independent_Review.md` | Supporting evidence or reference | Provides context, evidence, or a reusable example | Consult during the mapped gate; verify applicability and evidence limits | REFERENCE | RESTRICTED | Not product authority; validate against current owner decisions and active G0–G10 |

### 
CX_Knowledge_Assistant_Build_Kit\domain\packs\contact_center_wfm

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/CX_WFM_RESEARCH_NOTES.md` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/manifest.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |

### 
CX_Knowledge_Assistant_Build_Kit\domain\packs\contact_center_wfm\plugins

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/plugins/backlog_flow.py` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/plugins/driver_decomposition.py` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/plugins/erlang_c.py` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/plugins/SPEC.md` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |

### 
CX_Knowledge_Assistant_Build_Kit\domain\packs\contact_center_wfm\tools

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/tools/check_erlang.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/tools/validate_pack.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |

### 
CX_Knowledge_Assistant_Build_Kit\domain\packs\contract_test_minimal

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contract_test_minimal/definitions.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |
| `CX_Knowledge_Assistant_Build_Kit/domain/packs/contract_test_minimal/manifest.yaml` | Candidate runtime config, strings, schema, or domain-pack asset | Seed implementation defaults/interfaces and first WFM test pack | Map schema/defaults to generic core; load pack behind verified contract | PRODUCT-ASSET | RESTRICTED | P1 offline + P2 domain-agnostic; WFM pack is test/use-case only, never core defaults; runtime not implemented |

### 
CX_Knowledge_Assistant_Build_Kit\examples

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/examples/handoff-record-example.json` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/examples/preflight-record-example.json` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |
| `CX_Knowledge_Assistant_Build_Kit/examples/review-record-example.json` | Agent role, skill procedure, work-order or review protocol asset | Structures scoped engineering, checks, and independent assurance | Select by matrix for explicitly authorized build-time task | BUILD-RULE | RESTRICTED | A profile/skill does not grant tools or permission; follow session role, single-worker and PM authorization rules |

### 
CX_Knowledge_Assistant_Build_Kit\poc\database

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/database/CC_POC_create_and_load.sql` | Synthetic POC SQL schema/data loader | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | SQL writes fixture DB; never run except authorized disposable synthetic test DB |
| `CX_Knowledge_Assistant_Build_Kit/poc/database/cc_poc_reference.sqlite` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/database/CC_POC_VARIANT_create_and_load.sql` | Synthetic POC SQL schema/data loader | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | SQL writes fixture DB; never run except authorized disposable synthetic test DB |
| `CX_Knowledge_Assistant_Build_Kit/poc/database/cc_poc_variant_reference.sqlite` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/database/planted_problems.md` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/database/poc_data_map.yaml` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/database/variant_name_map.yaml` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |

### 
CX_Knowledge_Assistant_Build_Kit\poc\feasibility

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/feasibility/auto_discovery_probe.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/poc/feasibility/probe_output.txt` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/feasibility/README.md` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |

### 
CX_Knowledge_Assistant_Build_Kit\poc\generator

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/generator/build_golden.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/poc/generator/generate_poc_data.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/poc/generator/make_retail_minimal.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/poc/generator/make_variant.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |

### 
CX_Knowledge_Assistant_Build_Kit\poc\golden

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/golden/golden_questions.csv` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/golden/golden_questions.md` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/golden/reference_sql.sql` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/golden/reference_sql_variant.sql` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |

### 
CX_Knowledge_Assistant_Build_Kit\poc\mock_website

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/mock_website/mock_intranet.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |

### 
CX_Knowledge_Assistant_Build_Kit\poc\retail_minimal

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/retail_minimal/data_map.yaml` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/retail_minimal/golden_questions.csv` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/retail_minimal/retail_minimal.sqlite` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/retail_minimal/RETAIL_MIN_create_and_load.sql` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |

### 
CX_Knowledge_Assistant_Build_Kit\poc\v6_1_core_validation

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/v6_1_core_validation/README.md` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/v6_1_core_validation/results.json` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/v6_1_core_validation/results_2026-12-14.json` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |
| `CX_Knowledge_Assistant_Build_Kit/poc/v6_1_core_validation/run_core_harness.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |

### 
CX_Knowledge_Assistant_Build_Kit\poc\v6_validation

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/poc/v6_validation/check_bundle_integrity.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/poc/v6_validation/validate_fixtures.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Synthetic only; commands may write or generate files; no runtime/customer proof; run only when work order authorizes |

### 
CX_Knowledge_Assistant_Build_Kit\tests

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/tests/test_agent_skills.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tests/test_review_record.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tests/test_review_record_tiers.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tests/test_upstream_regressions.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tests/test_v63_readiness.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tests/test_wfm_plugins.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |

### 
CX_Knowledge_Assistant_Build_Kit\tools

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `CX_Knowledge_Assistant_Build_Kit/tools/check_agent_skills.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tools/check_review_record.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tools/check_v62_kit.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |
| `CX_Knowledge_Assistant_Build_Kit/tools/check_v63_readiness.py` | Synthetic fixture, golden, test harness, checker, or generator | Provides repeatable structural and synthetic regression evidence | Use in matching gate on disposable synthetic copy; read scripts before any run | TEST-ASSET | RESTRICTED | Inspect first: may execute code or write outputs; run only with explicit work-order scope on disposable synthetic data |

### 
provenance

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `provenance/AutoRAG_v6.1_Core_Kit.zip` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `provenance/AutoRAG_v6.2_Team_Kit.zip` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |

### 
source_v6

| Path | What it is | Benefit to the builder | How we use it (gate/module) | Use type | Status | Condition / why |
|---|---|---|---|---|---|---|
| `source_v6/ARCHIVE_NOTE.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `source_v6/bundle-manifest.json` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `source_v6/CLAUDE.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
| `source_v6/README.md` | Superseded version, frozen provenance, prior audit, or baseline | Explains decisions and lineage; may identify regression context | Cite only to understand provenance or migration; never implement from it | HISTORY | HISTORICAL | Superseded; use active v6.4 docs and current owner overlay |
