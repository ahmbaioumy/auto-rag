# v6.4 active inner-project instructions

**Required before any implementation:** read [release stamp and Opus handoff](../00_OPUS_HANDOFF.md), [AGENTS.md](AGENTS.md), [CONTEXT.md](CONTEXT.md), [AI Agent Skills Guide](AutoRAG_Agent_Skills.md), [Preimplementation Reference](AutoRAG_Preimplementation_Reference.md), [G0–G10 active start guide](docs/V6_3_START_HERE.md) (inherited filename), [inherited readiness report](audit/V6_3_READINESS_REPORT.md), [external checklist/ledger](audit/V6_3_EXTERNAL_CHECKLIST.json), [gate/module crosswalk](audit/V6_3_GATE_MODULE_CROSSWALK.md), [skill invocation matrix](docs/V6_SKILL_INVOCATION_MATRIX.md), and relevant owner decisions/ADR/work-order records.

The agent-skills guide covers reusable `SKILL.md` packages, AI-task triggers and validation. The local role profiles, skill procedures, and available tool integrations are distinct. Read each required skill; do not infer it was used from a role title, and do not claim an absent tool/API exists. `autorag-team` remains manually invoked.

The v6.3 source-history section below is retained, subject to the current v6.4 entrypoint, active owner decisions, session instructions, and usage gate above. Product claims require product tests; synthetic fixtures are not SQL Server, company data, model quality, UI, offline-installation, concurrency, or customer-acceptance proof. The latest owner direction makes per-source scheduled refresh required; the current config and fixtures still do not implement or prove a scheduler.

For changes to package files, update the outer and inner `CONTEXT.md` summaries as appropriate, then run `python build_v64_bundle.py` from the outer package root. Use `python build_v64_bundle.py --check` to identify stale generated index/hash/archive files.

---

# v6.3 controlling instructions · implementation readiness

**Historical source notice:** the following v6.3 governance text and inherited evidence are preserved for traceability; current active reading and G0-first instructions are above and in `../00_OPUS_HANDOFF.md`.

For a knowledge-layer, retrieval, or refresh change, also read [`AutoRAG_Knowledge_Layer_Refresh_Research.md`](AutoRAG_Knowledge_Layer_Refresh_Research.md) before the work order. Latest owner steering requires built-in per-source scheduled refresh; current v6.4 config and fixtures do not implement/prove a scheduler. Treat new numerical gate values in the report as recommendations until adopted in a work order, and honor fail-closed freshness/ACL behavior.

**Mandatory v6.3 handoff control:** use the current `tools/check_review_record.py`. First run preflight ending at committee; after unanimous reviews, the PM records a separate explicit authorization tied to the same work-order ID/scope hash and one named worker, then validate that preworker packet with `--handoff`. The checker never authorizes. A worker must not start before the PM makes that actual decision. Full postwork records must preserve the same authorization binding and PM identity through the last recommendation. See `docs/V6_3_REVIEW_RECORD_SCHEMA.json` and the v6.3 examples/tests. The v6.2 schema/example remain historical references only.

The controlling readiness findings and exact retests are in `audit/V6_3_READINESS_LEDGER.json`; owner-specific Q/G adaptations remain separate in `audit/V6_3_OWNER_ADAPTATIONS.md`. Keep artifact plans, synthetic fixture results and actual product runtime results distinct. No aggregate readiness percentage is defined.

## v6.2 historical instructions

The archived instructions below are retained as historical material, subject to the active v6.4 notice above.

**This is the active instruction set for the v6.2 build-time team package.** It governs organization and validation of development work; it does not add agent runtime behavior to the Auto-RAG product.

## Product boundary and instruction precedence

The product remains the local connector between existing company databases/files, a separate company knowledge layer, and user-supplied interchangeable local model(s). The connector mediates read-only, permission-filtered evidence; models receive no source credentials and never query source databases. No forced migration, training, source writes, or remote AI at product runtime. “Latest/current” requires a live authorized read with freshness and ACL checks; stale/unverifiable evidence fails closed. These Q01–Q26b requirements still govern product scope.

The build-time organization is separate: Opus may help develop the kit through the user’s configured Claude Code account/provider. That activity is not offline. Keep sensitive company/customer information out of prompts and public web research unless explicitly authorized for that destination. Use synthetic/public fixtures by default. Never describe the product’s local-only runtime constraint as proof that development-time model calls are local.

**[SUPERSEDED 2026-12-14 by `../00_OPUS_HANDOFF.md:40` and the v6.4 package order; kept as v6.2 history.]** Precedence for this package: (1) current workspace/manager role, autonomy and usage-gate instructions; (2) owner decisions Q01–Q28; (3) this v6.2 notice and `docs/V6_2_TEAM_PLAYBOOK.md`; (4) `docs/V6_2_GATES_G0_G10.md`, `docs/V6_2_ROLE_CATALOG.md`, `docs/V6_2_MODULE_STAFFING.md`, and ADR-006; (5) active v6.1 connector requirements/config and its synthetic proof; (6) other inherited v6/v5 design/history. The nested `provenance/AutoRAG_v6.1_Core_Kit.zip` is frozen historical material. Conflicting legacy directions inside it do not override v6.2 or Q01–Q28.

## Development workflow

The **main Opus session is the PM/orchestrator**: it scopes one work order, coordinates roles, records evidence, and makes the final internal recommendation after the area manager. It does not count itself as a committee voter, implementer, validator, auditor, challenger, or client. A separate read-only PM verifier may challenge the gate packet. Preserve the global Sol/Luna role split and mandatory usage gate; this package does not authorize spawning agents or modifying global policy.

Use the manually invoked `.claude/skills/autorag-team/SKILL.md` only when the user explicitly starts a scoped work order. Before any worker is authorized, document the user need and measurable value check, inspect reusable local assets/code and public ready-made components, and record exact version/license/provenance/CVE/security/offline/zero-install evidence. Then obtain unanimous written signoff from **2–4 separate reviewer contexts**, covering both technical/security and value/usefulness. Each vote sees the same frozen packet and scope hash; do not show votes to other reviewers until collected. Do not pretend the orchestrator’s own context is multiple agents. Dissent means revise and re-review or stop/no-build; consensus is a condition for work, not evidence that the design is correct.

Only after that pre-work gate may one named worker change files. Then run an independent validator, read-only auditor, independent challenger, simulated client proxy, area manager, and PM—in that order. The client proxy can assess a sanitized scenario against written needs; it cannot speak for a real client or grant acceptance. Actual pilot/customer acceptance is a separate human decision. Any scope, artifact, dependency, license, or security change invalidates prior votes and requires a new review record.

Agent teams are optional and experimental. Do not enable them, change `settings.json`, alter environment flags, publish, connect production sources, or make external writes automatically. The default team is explicit, sequential subagents under the user’s existing permission settings; workers may use only the approved worktree and synthetic fixture. If the available Claude Code tool surface cannot provide the required independent roles, stop or use a human-run review; never collapse independent roles into one context.

## Required reading before work

1. `docs/V6_2_TEAM_PLAYBOOK.md` and `docs/V6_2_GATES_G0_G10.md`.
2. `docs/V6_2_ROLE_CATALOG.md`, `docs/V6_2_MODULE_STAFFING.md`, and `docs/V6_2_SKILL_GAP_AUDIT.md`.
3. `docs/V6_2_REVIEW_PROTOCOL.md`, `docs/V6_2_REVIEW_RECORD_SCHEMA.json`, and the relevant inherited v6.1 requirements, matrix rows, and proof limits.
4. `.claude/skills/autorag-team/SKILL.md` for explicit orchestration steps and skill invocations.

## Evidence and claims

G0–G10 are evidence gates, not dates or delivery promises. Use the existing 18-row v6.1 matrix IDs and test statuses. The current runnable proof is a standard-library synthetic SQLite harness only; do not claim SQL Server, production ACL, LM Studio, model quality, OCR, LanceDB, or multiuser capacity as implemented. A passing structural review-record check means only `STRUCTURALLY_VALID_NOT_APPROVED`; a human owner must make any real release/pilot decision.

Use `python tools/check_review_record.py examples/review-record-example.json` to check the synthetic process example, and `python -m unittest discover -s tests -p "test_*.py"` for the protocol checker tests. The full builder runs inherited validators and the core harness from a clean temporary extraction. The historical `build_v61_bundle.py` is preserved only inside the v6.1 provenance archive; use `build_v62_bundle.py` from the outer v6.2 root.
