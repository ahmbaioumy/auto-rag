# WO-G9-R3 STAMP
PM (gates PM, Opus) approves WO-G9-round3-plan.md (v2 + verify minors) for implementation, 2026-12-22.
Plan sha256: 75bd675436f37b2f3f43ed0d69e255da7ba4f899ae9162afc1ce632953910b9e
Base: g9-build b5084bb. Reviews: v1 Neon FAIL; v2 Neon verify PASS (3 minors fixed here).
Rulings: top PM 2026-12-22 (recovery code, audit fields, SEC-11/12/13 texts, the S-B2 anchor, no UI barrier, 7 added rows, G5 audit line without sort_keys).
Conditions: code starts only after the G9 gate parts on b5084bb are reported; tests first; existing refusal tests never weakened; PROCESS RULE 2; mutation rule (named test + expected assertion).

Amendment 2026-12-22 (Dr.RAG audit 21): rows 17 (resolver binding, tests a-d with the real LoopbackForwarder) and 18 (the data-folder ACL read) added; BL-G9-05 closed with the probe evidence; BL-G9-07 reduced to the second-account proof. Neon check PASS (2 minors applied). Plan sha256: 711b8f05fc012326272981b1343592cc6b77fa84f97b57cc232e538bf60ad895.

G9 PM stamp 2026-12-22 22:43: "rows 1-4 design v3 3a55bf9 approved for build".

Fix 2 note (2026-12-23, torn-tail cut fsync failure across process restart): within the same process, `_pending_cut_offset` keeps operations refused (MSG-SEC-12) until `_cut_to` both truncates and fsyncs, emitting exactly one `ledger_tail_cut` at the original offset. If the process crashes before that fsync completes, a new process sees either (a) the truncated, hash-valid chain (safe; only the uncommitted torn tail and the `ledger_tail_cut` audit row are lost) or (b) the torn tail still on disk (safe; next start cuts, fsyncs, and audits `ledger_tail_cut`).

Fix 2c note (2026-12-23, test only): test_finding_8 expectation for the "total deadline ignored" mutant changed from "ModelDeadlineError" to "not less than 25"; the mutant always ends in a late ModelDeadlineError (model_adapter.py:584/606 raw clock) so the killing assert is the chunk-count one in test_g9_deadline.py:232.

Fix 2d note (2026-12-23, test only): test_queue_overflow_rejected_msg_off_06 and two parked-thread tests in test_g9_release_boundary.py now release and join their threads in a finally (no assert weakened, engine unchanged); the "no pending backlog" mutant expects "0 != 1".

Fix 2e note (2026-12-23, test only): the queue test polls with its own _QUEUE_WAIT_SEC (180.0); the "no pending backlog" mutant shortens only that, so waiting for the first request to start (entered) keeps its full wait.

Fix 2f note (2026-12-23): forwarder sessions no longer limited by the connect timeout (egress_guard._handle_client; tests test_g9_forwarder_session.py); core-purity renames (commit_retry_pause_sec, _defer_audit, pending_full); test_c3_company_api expects the two named audit rows; ModelDeadlineError and its bases moved to engine/stop_errors.py (model_adapter re-exports the same classes).
