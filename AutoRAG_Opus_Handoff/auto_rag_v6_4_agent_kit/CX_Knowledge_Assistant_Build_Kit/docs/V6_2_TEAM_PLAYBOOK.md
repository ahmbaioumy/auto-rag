# v6.3 active Opus team playbook (v6.2 history retained)

**Purpose.** Organize development of the Auto-RAG product with a small simulated technology company and client perspective. These are development roles only. The shipping product has no agent-runtime requirement. Before work, read `V6_3_START_HERE.md` and the v6.3 audit; use the exact G0–G10 sequence in `V6_2_GATES_G0_G10.md`; gates have no promised calendar dates.

## Team charter

- The main Opus session is the **PM/orchestrator**: make one bounded work order, pass evidence to specialist roles, keep the review record, and make the last internal gate recommendation after the area manager. It is not a committee voter, coder, independent validator, auditor, challenger, or client.
- Each scoped task follows this chain:

```mermaid
flowchart LR
  A[Need + measurable value] --> B[Local reuse + public ready-code search]
  B --> C[Security, license, provenance, offline / zero-install review]
  C --> D{2–4 separate reviewer contexts
  technical + security + value}
  D -->|Dissent or missing evidence| E[Fact-check, revise, new scope hash
  or stop / no-build]
  E --> D
  D -->|Unanimous evidence-backed yes| F[PM authorizes one worker]
  F --> G[Independent test validator]
  G --> H[Read-only auditor]
  H --> I[Independent challenger]
  I --> J[Simulated client proxy
  diagnostic only]
  J --> K[Area manager review]
  K --> L[PM final internal recommendation]
  L --> M[Human owner/client acceptance
  required for pilot]
```

- Reviewers are 2–4 *separate* subagent contexts, not multiple personas in the lead’s own context. Votes are private until the complete set is collected. No majority vote: every reviewer must return an evidence-backed yes for the frozen scope. A no, conditional vote, absent role, missing proof, or unresolved dissent blocks implementation. A focused fact-check can address the disagreement; if the relevant artifact changes, the work order and review packet get a new hash and the committee re-reviews it. If consensus still fails, record no-build and escalate to the owner.
- Minimum coverage at every committee: an independent technical/reuse assessment, an independent security/provenance/offline assessment, and an independent value/usefulness assessment. For low-risk, two people may cover the three dimensions only when both assess the complete packet and the recorded assignments show no gap. Default medium/high-risk committee size is three; add a fourth specialist challenger for new dependencies, permissions/ACL, remote imports, sensitive data, or model/supply-chain risk.
- The pre-work packet is frozen before reviewer calls: user need and business benefit; scope and exclusions; all 18-row touch map; existing-code search; public component search; source/version/license/hash/CVE evidence; standard-user/offline/no-network/no-admin assessment; proposed validation plan; and “no-build” alternative. Do not put private company/customer material into public searches. Do not claim current source system or an actual customer has accepted a simulated scenario.
- After unanimous authorization, one named worker edits in the assigned branch/worktree. No parallel writers or nested agent teams. Tests run on synthetic data in an isolated copy; no production credentials or source DB write access. The test validator, auditor, challenger, client proxy, area manager, and PM each have a separate deliverable. The auditor and challenger cannot alter the files they review.
- The **client proxy** answers only from an owner-supplied, sanitized user-need card. Its result is a hypothesis check, never customer evidence or release authorization. The **end-user advocate** evaluates usability criteria and can request user research; it cannot claim a real usability test ran when none did. Actual client/pilot acceptance requires a named human decision after the PM’s internal recommendation.
- Changing scope, files, dependencies, access, model, evidence, or a passing result invalidates reviews bound to the previous SHA-256 scope hash. Re-run only the reviews/tests affected by the declared change, but the PM must verify the full required sequence again before passing a gate.

## Review packet and decision record

Use `V6_2_WORK_ORDER_TEMPLATE.json` for inherited task fields. For the active v6.4 workflow, use the inherited `V6_3_REVIEW_RECORD_SCHEMA.json`; the v6.2 schema is historical. Record the work-order ID, gate/EXT/OWN mapping, user need, measurable benefit/baseline/target, scope and artifact hashes, local/public reuse search, license/provenance/CVE/offline evidence, independent committee IDs/votes, explicit PM handoff and one worker, tests, auditor/challenger evidence, labeled proxy output, area-manager review, PM recommendation and owner decision state. Run `python tools/check_review_record.py --preflight <prework-record.json>` then the PM-authored handoff `--handoff` before any worker. The checker cannot give authorization.

The structural checker reports a separate preflight, recorded handoff, and full-record state; none is an owner gate pass or release approval. It checks required structure and sequence, not the truth of results, human identity, cryptographic signatures, consensus quality, product security, or approval. A clean check is never a gate pass by itself. The synthetic worked dissent/rework is narrated in `V6_2_SAMPLE_REVIEW_ROUND.md`; examples remain structural illustrations only and do not show actual independent votes or client acceptance.

## Component reuse and safety review

Reuse the exact ready project code/API first. For every candidate, locate its direct upstream source and exact version; inspect maintenance/release history, full dependency tree, SPDX/full license text and model-weight terms separately, provenance and hash/signature, CVE/upstream advisories with scan date, supported Windows/Python/CPU/Arabic needs, tool permissions, offline artifact closure, no-admin/portable fit, egress behavior, rollback, and benchmark protocol. A license identifier is not a license review; a clean CVE scan does not prove security. If no suitable code exists, write the specific gap and minimum adapter before custom work.

Keep public web research separate from product runtime website import. Product runtime stays offline by default; only the already authorized admin-controlled import mode can fetch public website content. If dependency metadata, model weights, signed provenance, a local wheelhouse, or an offline smoke test is absent, mark the reuse/security review incomplete and do not authorize a worker for that dependency.

## Distinct build-time agents

The discoverable role profiles live in `.claude/agents/`. Core role instructions and tool boundaries are summarized in `V6_2_ROLE_CATALOG.md`; module-specific worker specialization and named test IDs are in `V6_2_MODULE_STAFFING.md`. Read-only roles have no Bash/Write/Edit tools. Only the assigned worker edits; the validator may use Bash only for the prescribed isolated tests. Tool restrictions are not a substitute for the parent session’s permission policy or an isolated worktree.

Use the existing inherited skills only when their scope applies. `V6_2_SKILL_GAP_AUDIT.md` records the actual 22 inherited skills, the additional manual v6.2 orchestrator skill, content fit, and gaps. The v6.1 counts/matrix are preserved as historical evidence and corrected in the active invocation matrix.

## Research basis

This workflow is informed by Anthropic’s official [subagent guide](https://code.claude.com/docs/en/sub-agents), [agent-team constraints](https://code.claude.com/docs/en/agent-teams), and [skills/permission frontmatter](https://code.claude.com/docs/en/skills); the [GOV.UK user-needs](https://www.gov.uk/service-manual/user-research/start-by-learning-user-needs) and [service-success measurement](https://www.gov.uk/service-manual/measuring-success/measuring-the-success-of-your-service) guidance; NIST’s [SSDF](https://csrc.nist.gov/pubs/sp/800/218/final) and [GenAI risk profile](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf); and component traceability from [CISA SBOM guidance](https://content.govdelivery.com/accounts/USDHSCISA/bulletins/422a7eb) and [SPDX licenses](https://spdx.org/licenses/). These sources describe practices and tool behavior; they do not certify this project or its reviewers.
