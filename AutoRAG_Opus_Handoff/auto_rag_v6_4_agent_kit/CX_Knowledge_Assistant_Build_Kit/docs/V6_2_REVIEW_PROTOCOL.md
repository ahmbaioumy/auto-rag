# v6.4 active scoped work and review protocol (inherited v6.3 schema; v6.2 history retained)

## Required order

1. State a user need, measurable benefit, affected workflow, baseline and explicit no-value condition.
2. Inspect current local project code, tests and skills; search mature public ready-code only as permitted. Record candidates rejected as well as selected, versions, direct links, evidence and gaps.
3. Independently assess license/provenance, dependencies, CVEs, offline operation, standard-user/zero-install fit, source-data boundary, secrets, rollback and maintenance. An unsafe or unverified candidate is not approved for reuse.
4. Freeze a work-order hash and request 2–4 genuinely separate reviewer contexts. Technical/reuse and value review are mandatory; security/offline review is mandatory for a change touching those concerns. Each voter receives the same scope and evidence. Every vote is explicit yes/no with rationale. Unanimity is required. Any dissent means no implementation; revise scope/evidence and request a fresh vote set.
   Before a worker exists, run `python tools/check_review_record.py --preflight <prework-record.json>`. `PREFLIGHT_COMPLETE_NOT_AUTHORIZED` means only that the packet is structurally complete; it is not authorization. Missing reviewers, skipped stages, dissent, malformed/unsafe flags, stale scope or a met no-value condition must fail preflight.
5. After preflight, the PM/orchestrator separately makes the actual implementation decision and records one named worker in `worker_authorization` with `authorized=true`, role `pm_orchestrator`, UTC timestamp, work-order ID and exact scope hash. Add the matching `authorization` event after the committee; no worker or postwork event may yet be present. Run `python tools/check_review_record.py --handoff <handoff-record.json>`. `WORKER_HANDOFF_READY_PM_AUTHORIZATION_RECORDED_NOT_TOOL_APPROVAL` means the tool verified the PM-authored record structure; the command itself never authorizes work. If the PM does not make that decision, do not edit files. The worker stops if scope/hash changes or an unanticipated safety issue appears.
6. A separate validator runs positive and negative tests in a clean/isolated copy. It reports raw commands and results.
7. A read-only auditor reviews the exact diff and evidence; a separate challenger attempts counterexamples and identifies assumptions.
8. The client proxy and end-user advocate review the behavior as simulations and label it as such. No proxy result is real user acceptance.
9. Area manager reviews all evidence and unresolved items. PM/orchestrator records its recommendation last. Owner decisions and existing owner gates remain binding.

## Invalidation and no-build rules

Every work order has a SHA-256 over canonical JSON of its full content excluding the `scope_hash` field itself; include artifact paths and hashes in `artifact_hashes`. Each reviewer and event repeats this hash. A mismatch means re-freeze and collect new votes. The PM authorization object, authorization event and named worker must bind to that same work-order ID/scope hash. After the single worker produces a diff, calculate a SHA-256 manifest/change hash; worker, validator, auditor, challenger, proxy, area manager and PM-last events must all reference the same value. The same PM/orchestrator identity may make the handoff decision and final internal recommendation, but cannot vote on the committee or be the worker. Any changed artifact invalidates downstream reviews; never edit a vote or verdict retroactively. The checker validates required structure, fields and hashes as recorded; it cannot authenticate listed hashes against external files, prove cognitive independence, that a human read a link, that a client values the change, or that software is safe. Those are reviewed judgments with evidence.

Record `NO_BUILD` when expected client value is not demonstrated, `REWORK` for fixable evidence/technical gaps, and `REJECT` for unacceptable safety or infeasible constraints. Do not lower thresholds to force a pass. No real production DB, credentials, publication, network configuration, system setting, or package installation is used by this build-time process.

## Reviewer sizing

Use three independent contexts by default (technical/reuse, security/offline, value). Two can cover all dimensions only for a low-risk change if two distinct reviewers each provide direct evidence for every required dimension. Use four for high sensitivity/novel dependency/large user impact. Separate agent contexts are not automatically independent merely because they have different role labels. If genuine independent instances cannot be launched, set `committee_status` to `not_run`; the worker is not authorized.

For the active v6.4 workflow, use the G0–G10 start guide at `../docs/V6_3_START_HERE.md` (inherited filename), `V6_3_REVIEW_RECORD_SCHEMA.json` (inherited schema), and the `../examples/preflight-record-example.json`, `../examples/handoff-record-example.json`, and `../examples/review-record-example.json` examples. The v6.2 schema and protocol text are historical.
