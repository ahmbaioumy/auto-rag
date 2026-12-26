---
name: work-protocol
description: "Use for every task: the work, challenge, audit, validate cycle and gate rules."
---

# Work protocol

**Work** - name the spike task (or, after the spike, the re-planned task) and the design section; write a failing test; make the smallest change that passes.
**Challenge** - write 3-7 bullet risks: what breaks, assumptions, hardcoded values, CC-specific shortcuts, admin confusion, Arabic text, large data, offline. Resolve each.
**Audit** - run `audit-checklist`. The independent auditor (`.claude/agents/senior-rag-auditor.md`, never the author) returns evidence-linked findings and does not authorize work or approve a gate.
**Validate** - unit + dev-set golden tests; the evaluation harness runs held-out sets at gates. Paste command and result.

## Code debugging and red/green loop

Use this section when the task asks to fix an implementation defect or add behavior. It does not authorize edits; use only after the current work-order handoff names the worker and frozen scope.

1. Reproduce the failure with the smallest safe fixture; preserve the original error, command, environment, and expected behavior. If the failure cannot be reproduced, state that and stop before speculative changes.
2. Read the relevant call path and test/log evidence. Write down competing causes and run a discriminating check; do not patch the first plausible line.
3. Add or correct a regression test that fails on the unfixed behavior (red). Confirm it fails for the intended reason, not setup noise.
4. Make the smallest general fix; run the targeted test (green), adjacent regression suite, and relevant golden/held-out checks. Do not weaken, delete, or relabel a failing test to obtain a pass.
5. Review the diff for unintended scope, data writes, credentials, network calls, and new dependencies. Record the root cause, changed paths, exact commands/results, and remaining uncertainty.

**Routing check:** “debug the Python exception in the connector fixture” uses this procedure; “find why customer service level dropped from yesterday’s data” routes to `diagnosis-engine` and its business-evidence claim levels. Do not confuse code debugging with the product’s data diagnosis feature.

**Evidence of completion:** original reproduction, red regression output, green targeted/regression outputs, diff summary, and independent validator result. A plausible explanation without a regression is not a verified fix.

Record one line per task in `docs/worklog.md`:
`| date | task | decision | evidence path |`

Gate blockers: any hardcoded value, any failing golden test, any CC-specific special case in `engine/`, any admin step needing code or a terminal, any outbound connection outside the allow-list.

For v6 tasks, first consult `docs/V6_SKILL_INVOCATION_MATRIX.md` and `docs/V6_REQUIREMENTS_TRACEABILITY.md`; record invoked skills. Q19 permits only verified progressive slices. Explicitly label fixture/spec evidence separately from implemented runtime. Q26b live-freshness and Q26a credential-isolation tests are required before a connector claim.
