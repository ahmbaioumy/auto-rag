# Final architectural review of package v3.1.1

**Date:** 2026-12-11 · **Input:** GPT "Final architectural challenge" · **Result:** package corrected to **v3.2**.
**Status of the product:** specification and build kit only. No application code exists. No product test has been run.

**What was actually executed during this review** (on the POC reference data in SQLite, with Python):
- the four-term utilisation decomposition on P1-P4 (the identity holds to 1e-6);
- the Erlang C counterfactual with Shapley weights on P1-P3, and its fit against observed service level;
- two planner traps: service level across voice queues on 26 Nov as a ratio of sums (81.0%) vs a mean of queue values (81.4%);
- generation and SQL Server-syntax parsing of the extended retail test data (R1-R5).

Everything else below is a specification change or a reasoned finding, labelled as such.

Severity: **Critical** = would make the system give wrong answers or break security in normal use. **High** = wrong under realistic conditions or a broken security claim. **Medium** = genericity or consistency defect that would mislead the build. **Low** = wording.

## 1. Findings

| ID | Area | File and section | Basis | Severity | Consequence | Correction (v3.2) |
| --- | --- | --- | --- | --- | --- | --- |
| F-01 | Diagnosis maths | `DIAGNOSTIC_VALIDATION.md` §4 (v3.1); `plugins/SPEC.md` | **Verified** numerically | High | v3.1 ranked volume, AHT and staffing ln-ratios. They are valid parts of one quantity (utilisation), but the planning gap ln(required ÷ scheduled) was missing and the ranking was presented as if it measured service-level impact. Service level reacts non-linearly to utilisation, so the same ln-ratio does not cost the same service level | Exact four-term decomposition: volume + AHT + planning gap + attendance gap = ln(ρ_actual ÷ ρ_required). Identity verified on P1-P4. Three questions kept separate: utilisation (A), planning vs attendance (B), service-level impact (C). Timing residual added |
| F-02 | Diagnosis maths | `DIAGNOSTIC_VALIDATION.md` §4 C | **Verified** numerically | High | An Erlang C counterfactual under overload is badly wrong in absolute terms because it ignores abandonment. Model vs observed service level: P1 8.7% vs 21.3%, P2 0.4% vs 10.0%, P3 0.0% vs 9.6%. Reporting "staffing cost 90 points" would be false precision | Voice uses Shapley counterfactuals for **ranking**; if model and observed differ by more than 10 points, no point figures are given and a model-fit warning is shown. Chat and messaging use an empirical monotonic curve only with 4 or more weeks of history (the POC has less, so none). Email: none. DV-15 to DV-19 added |
| F-03 | Profile integrity | `COMPANY_PROFILE_SPEC.md` §3, Export row (v3.1) | **Verified** (text says "signed file (profile JSON + SHA-256)") | High | A checksum is not a signature: anyone can edit an exported profile and recompute the hash. CP-04 promised tamper detection it could not deliver | §3a: SHA-256 for corruption, HMAC-SHA256 (key in OS key store) for local stores, Ed25519 signatures for exports, trusted-key fingerprint approval on import. CP-04 rewritten; CP-08 and CP-09 added |
| F-04 | Plugin integrity | `PLUGIN_SECURITY_MODEL.md` §2; `COMPANY_PROFILE_SPEC.md` `plugins` section | Reasoned from spec | High | Approved plugin hashes were stored in the profile with no authentication, so editing the list would bypass hash pinning | Approval records protected by HMAC (S18, PS-13) |
| F-05 | Plugin isolation | `PLUGIN_SECURITY_MODEL.md` §1; `THREAT_MODEL.md` S10 | Spec silent (**verified**); per-user secret stores are platform facts | High | The worker runs as the same OS user, so it could read the user's files and, on Windows, decrypt that user's DPAPI secrets. The boundary was not stated | Worker restrictions written out (isolated interpreter, cleared environment, empty folder, no inherited handles, audit hook for file, network, process and ctypes, resource limits, JSON only, no customer text). Stated plainly: fault isolation for first-party code only; third-party packs refused until OS-level isolation exists; production engine runs as a dedicated service account. PS-09 to PS-13 added |
| F-06 | Query planner | `SEMANTIC_QUERY_PLANNER.md` §2 and §5 | Spec omissions **verified**; two figures measured | High | Plans that are valid but analytically wrong were still possible: a filter applied to one side of a ratio, totals over missing time buckets, summing forecast snapshots, today's structure applied to the past, one service level across queues with different thresholds (15 s vs 20 s), part of a month against a full-month target, unweighted means and summed distinct counts | Rules R13-R19 and tests QP-11 to QP-18; §7 lists what the planner still cannot guarantee; two new config keys (`planner.*`) |
| F-07 | Genericity | `EVALUATION.md` E15; `poc/retail_minimal/` | **Verified** (v3.1 retail data had one fact at one grain) | Medium | E15 proved only the easy path, and "no core change" had no evidence | Retail gains a monthly target fact and question R5 (drill-across across grains, partial-period rule). E15 evidence must show the same `engine/` hash for both pack runs |
| F-08 | Genericity | `config/config.schema.yaml` `roles.scope_dimension` = "Queue", `roles.scope_column` = "allowed_queues" | **Verified** | Medium | Contact-center defaults inside core config contradicted the generic-core rule | Defaults empty; set at setup; POC test profile sets Queue and allowed_queues |
| F-09 | Genericity | `config/config.schema.yaml` group `chat` | **Verified** | Medium | The app's own feature name equals the pack channel name "Chat", so the purity check would flag core code (false positive) or need a blanket exception | Group renamed `conversation` |
| F-10 | Docs | `HANDOFF_PROMPT.md` step 2 | **Verified** | Medium | The builder would not read the four v3.1 specifications | Reading list completed; points to the Phase 0 plan |
| F-11 | Docs | `ARCHITECTURE.md` intro | **Verified** | Low | Process list omitted plugin workers | Corrected |
| F-12 | Docs | `ARCHITECTURE.md` C16, `backlog.md` P5-05 | **Verified** | Low | Security range S1-S17 after S18 was added | Corrected to S1-S18 |

No critical finding remains open.

## 2. Hidden contact-center assumptions in core specifications (point 5)

| Where | Assumption | Verdict |
| --- | --- | --- |
| Config `roles.*` defaults | Queue-based scoping | Fixed (F-08) |
| Config group `chat` | Pack word as core name | Fixed (F-09) |
| `EVALUATION.md` E7, E8 | Contact-center golden questions | Acceptable: these are pack suites; E15 is the core suite |
| `ARCHITECTURE.md` question-execution example | Prestige example | Acceptable: example text, not a rule |
| Diagnostic framework (C-core) | Effects in "agent equivalents" (v3.0) | Already removed in v3.1; effect unit is declared by the pack |
| Planner R17 example | Per-queue thresholds | Rule is generic ("member-specific parameters"); example only |

## 3. Documentation consistency (point 6)

Checked against each other: ADR-001, REVIEW-v3, README, PRD, ARCHITECTURE, backlog, config, HANDOFF. Resolved: version labels (v3.2), phase count (nine, 0-8), component count (23), evaluation categories (16), threats (18), skills (21), settings (117), pack version (1.3.0), profile integrity wording, plugin boundary wording. Historical labels inside review documents ("v3.0 review") are intentional.

## 4. Recommendation

**Ready for Phase 0: yes, after your approval.** Phase 0 builds only foundations (config, secrets and keys, network guard, purity check, pack loader, databases, evaluation harness). It does not depend on any open question below.

**Decisions for the product owner** (D1-D5 carried from v3.1, D6-D8 new):
1. D1 Customer-data masking default in production (recommended: on).
2. D2 Materiality threshold for drivers (proposed 10%).
3. D3 Chat and WhatsApp: contribution analysis only, no staffing figure, and in the POC no service-level impact estimate.
4. D4 Evaluation gate thresholds (`evaluation.*`).
5. D5 Keep the retail test pack as a permanent genericity test (not a product).
6. D6 Production engine runs as a dedicated service account (needs IT at install).
7. D7 Profile exchange uses installation keys whose fingerprints an admin confirms in person.
8. D8 Third-party domain packs stay disallowed until OS-level isolation is built.

**Technically unproven** (assumptions until a phase proves them):
- That diagnoses match reality: the POC data is synthetic and partly generated with the same voice model being tested.
- That SQL Server runs acceptably on the Mac mini under Docker emulation (Phase 0, P0-07; fallback: a Windows PC).
- That a local model of about 14-32B parameters on the Mac mini meets accuracy and response-time needs (Phase 1 bake-off).
- That automatic mapping reaches the E2 and E3 gates on unfamiliar names (Phase 2).
- That Python audit hooks and resource limits behave the same on macOS and Windows (Phase 1).
- Arabic or transliterated source table and column names.
- Empirical service-level curves for chat (needs at least 4 weeks of real history).
