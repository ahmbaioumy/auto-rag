# Synthetic example: dissent, repair, and a no-value stop

This is a training example only. It is not a record of actual independent AI votes, customer research, production data, or a passed product gate.

## Example vertical slice

**Need:** a staff member asks for a current approved sales total and sees the source timestamp. **Target:** later, an actual-user study measures whether the task completes within 60 seconds and avoids opening a separate report. **No-value rule:** do not build if the existing report is just as quick or evidence is ambiguous.

1. Analyst records the need, baseline task and measurable outcome. Reuse researcher finds the existing v6.1 synthetic SQL harness; no new framework is justified. Security reviewer confirms the scoped fixture is synthetic, connector behavior is read-only, no model call or runtime network is used. The work order is frozen and hashed.
2. Three separate reviewer contexts review that same hash. The technical reviewer votes yes on query parity. Value reviewer votes yes conditionally on measuring task time. Security reviewer votes **no** because a draft query planner accepts an unverified table relationship; committee is not unanimous, so no worker is authorized.
3. Analyst and architect revise the work order to restrict the example to a verified single-table aggregate; they record the deferred join case and recompute the scope hash. Earlier votes are invalidated. New distinct reviewer contexts review the new scope; all vote yes with direct evidence and security coverage.
4. One worker implements only the authorized fixture example. An independent validator checks exact equality with an independently computed expected total, a forbidden-table negative, freshness timestamp and zero source writes. Auditor inspects diff/raw logs read-only; challenger tries stale cache and unauthorized prompt cases. Client proxy labels feedback simulated. Area manager recommends hold until a real user task study. PM records hold last.

This example shows that technical feasibility can pass while the client gate remains open. Simulated proxy feedback cannot replace the real user study.

## Negative control: valid code with no user value

Suppose an optional dashboard widget is technically correct, reuses existing code, and all safety reviews pass. The client proxy and analyst find that no user task becomes faster, clearer or safer; the no-value condition was explicitly met. Record `no_build`, keep the test result as technical evidence, and do not authorize implementation/rollout. The structural checker should reject a record that omits its value target; when a well-formed record reaches a documented `no_build`, it remains a no-build decision, never an approval.
