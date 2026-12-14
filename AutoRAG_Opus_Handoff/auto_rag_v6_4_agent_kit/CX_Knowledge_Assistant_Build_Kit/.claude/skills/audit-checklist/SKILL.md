---
name: audit-checklist
description: Use when auditing any deliverable before a task closes or a gate is passed.
---

# Audit checklist

- [ ] Traces to a spike task / design section; nothing extra built
- [ ] No hardcoded values; new keys in config schema with help text and screen
- [ ] No outbound connection outside the allow-list; works offline
- [ ] Read-only respected (DB account, Web Reader blocked words)
- [ ] Build needs zero human input; nothing blocks chat waiting for an admin (except role setup, fail closed)
- [ ] Numbers come from planner-built SQL over data, never the model
- [ ] Unknown additivity is not summed; sample tables never give totals
- [ ] Unlabelled numbers only from verified (proof) or admin-verified items; labels rendered by code
- [ ] Secrets (hashes, salts, government ids, card numbers) never indexed, sent to the model or shown; contact data (phone, email, customer references) never indexed or sent to the model as context (D26); the users table never read
- [ ] Role scope enforced in code, including the value index
- [ ] Admin can do it through screens in plain English; errors are plain and actionable
- [ ] Tests written first; unit and golden tests pass; evidence pasted
- [ ] Arabic text inside data handled (storage, search, display); Arabic questions are deferred (D5)
- [ ] Core-purity word check passes (AST scanner deferred, D18); no domain words or CC special cases in `engine/`; passes with no pack
- [ ] Retrieved text cannot change plans or tools; only the authoritative folder or view/report SQL can set definitions
- [ ] Passes on all dev sets (CC_POC, VARIANT, DIRTY, RETAIL_MIN)
- [ ] Worklog line recorded
- [ ] v6/Q26a: local connector separates source credentials from interchangeable user models, source remains immutable, no forced migration/training, and connect/test/build/ask is explicit
- [ ] v6/Q26b: “latest” uses live read or validated source+ACL watermarks; insert/update/delete/schema/ACL revocation, stale-cache denial, offline fail-closed, atomic failure rollback and idempotent replay have evidence
- [ ] Q13: permissions are checked before candidate retrieval, cache, model context and export; denial and revocation controls pass
- [ ] Q18: verification is independent; same-model self-check and confidence alone do not count
- [ ] Every claim names whether it is an implemented runtime, a fixture-level proof, a design, or untested

## Independent review procedure

Use when reviewing a deliverable or gate packet, not when drafting the implementation. Read the exact frozen artifact/diff, work order, tests, and output files directly. Start findings from evidence, not from the worker’s summary. For each acceptance criterion mark `PASS`, `FAIL`, `PARTIAL`, or `NOT RUN` and link the artifact/test. Record contradictions and omitted tests; absence of evidence is `NOT RUN`, not a pass.

Do not modify the reviewed artifact, vote on your own work, equate different profile names with independent reasoning, or claim an audit/checker authorizes the project. The auditor reports findings; the designated area manager and PM make their existing scoped decisions in order. A changed scope/hash invalidates the associated review.

**Positive trigger:** “Independently review this exact G4 diff and its frozen test output for unsupported claims.”  
**Near-miss:** “Help me design a new query planner before any code exists” routes to architecture and reuse research, not a closure audit.  
**Expected evidence:** criterion-by-criterion statuses, direct evidence links, negative-test result, unsupported-claim list, and unresolved blockers without edits.
