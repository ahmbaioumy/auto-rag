# WO-G9 Round 3 Plan v2 (plan only, no code)

**Base:** `b5084bb`. Previous version: `WO-G9-round3-plan-v1.07af5103.bak.md`. Design: `WO-G9-SEC-plan-v2.md` (stamped). Binding input: top-PM rulings 2026-12-22 and decisions log lines 99 and 107. Worker: Luna. Last round.
**Gate:** code starts only after G9's gate parts have run on `b5084bb`. Before any edit, run the new/reversed tests of rows 1-9 and 12-13 on `b5084bb` and record them **failing** (Run Request 1). All paths are under `autorag/` (engine/, tests/); strings file = `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/strings.en.yaml`.
**Rules for every row:** tests first; kept refusal tests stay **unchanged** (`test_ledger_signed_with_another_key_is_refused`, `test_two_or_more_steps_behind_is_refused`, `test_g9_auth_store` wrong-password cases); new behaviour gets NEW tests next to them. Stored secrets are never logged.

| # | Tests first (named, new unless "kept") | One-line change | Exit criterion |
|---|---|---|---|
| 1 Ledger key | `test_g9_ledger_recovery.TestLedgerKey`: `test_session_key_rotation_keeps_ledger_valid`; `test_pending_redo_seal_survives_session_key_rotation`; `test_planned_key_change_writes_signed_handover_entry`; `test_key_change_without_handover_refuses_msg_sec_12`. Kept: wrong-key refusal. | Own ledger HMAC key + key id from the vault; `ledger-mac` and `ledger-seal` derive from it, not from the session key (`auth_store.py:258,331,338`); a planned change writes a handover entry signed by the old key naming the new id. | Sign-everyone-out changes only the session key; ledger stays valid; unsigned/foreign key still refused (SEC-12). |
| 2 Recovery action | `TestOwnerRecovery`: `test_multi_step_behind_recovers_only_with_code`; `test_recovery_ends_all_sessions_and_forces_password_change`; `test_recovery_after_ledger_key_replacement`; `test_backup_restore_needs_code`; `test_recovery_audit_fields_and_no_code_in_audit`. Kept: 2+-steps-behind normal sign-in refusal (SEC-08). | ONE action: this PC, Windows account owning the data folder, never web; owner = recovery code (log:99,107); moves DB forward, ends sessions, forces password change, starts fresh ledger, audits (time, action, admin account name, old/new key id, sessions ended, rights disabled, result). | Wrong/absent code = nothing changes. Never the code or anything derived in audit. |
| 3 Code rules | `TestRecoveryCode`: `test_code_shown_once_and_long_random`; `test_stored_as_slow_salted_hash_readable_without_vault`; `test_wrong_codes_grow_wait_never_lock_forever_and_are_audited`; `test_new_code_after_use`; `test_lost_code_has_no_back_door`. | Code made at first set-up; scrypt/PBKDF2 salted hash file outside vault; wait doubles per wrong try; new code issued after every use. | All five pass; no plaintext/hash in audit or logs. |
| 4 Untrusted rights, empty store | `TestOwnerRecovery`: `test_rights_disabled_until_admin_confirms`; `test_start_again_empty_store_never_opens_old_data`. | Recovery marks every right untrusted/disabled until an admin confirms; "start again" creates a new data identity so old rows cannot be read under the new admin. States exactly what is lost. | Old data stays unreadable; next admin sign-in shows recovery date/time. |
| 5 Version marker | `test_g9_auth_store.TestStoreVersion`: `test_marker_written_in_db_and_ledger`; `test_other_version_refused_msg_sec_11_before_schema_change`; `test_marker_mismatch_refused_msg_sec_12`. | Write marker at creation in DB and ledger header; check before any schema change. | Other version never opened; migration = G10 rule (log:99). |
| 6 Redo/abort ledger | `TestRedoAbort`: `test_commit_autorollback_abort_written_under_write_lock_with_concurrent_writer` (Opus HIGH); `test_abort_write_failure_refuses_all_writes_never_redoes_after_sec_13` (Opus MED); `test_failed_abort_entry_is_signed_and_chained`. | `_abort_open_intent` re-takes `BEGIN IMMEDIATE` when `in_transaction` is False (`auth_store.py:186-199,421-431`); if the abort cannot be written, the store refuses writes until it is. | `verify_ledger()` True and sign-in works after concurrent `disable_user`; caller told SEC-13 is never silently redone. |
| 7 `change_password` | `test_g9_auth_store.test_change_password_rechecks_authorization_inside_single_transaction`; `..._refused_when_locked_out`; `test_change_password_with_token_validates_inside_transaction` (Opus/Sol, Neon 8). | One `BEGIN IMMEDIATE`: reconcile, active, lockout, old password, account incarnation, then password+generation+epoch+ledger (`auth_store.py:686,766-780`). | Interleaved reset/disable/recreate is never overwritten. |
| 8 Release point (adapter, SQL, company API) | Reverse `test_g9_release_boundary.TestStopInsideTheDecision.test_deadline_passing_inside_the_decision_does_not_recall_the_answer` (to refusal); restore `test_g9_deadline.TestSingleReleasePoint.test_deadline_passing_during_success_audit_never_returns_the_answer`; new `TestSqlReleasePoint`, `TestCompanyApiReleasePoint` (stop and deadline inside decision, during audit); `test_halt_kills_child_while_audit_db_locked`. | Same as G5: under ONE lock: checks (stop, deadline), audit, `return` as the last statement inside it; `halt`/`_set_halted` set the stop flag and kill the child BEFORE taking the lock; add `deadline` to `execute_query` and `call_company_model_api` (`sql_connector.py:782-838`, `company_api_tls.py:214-315`, `model_adapter.py:559-589`). No UI receipt barrier. Note: the order must satisfy BOTH `test_deadline_passing_during_success_audit_never_returns_the_answer` and "no `status=ok` row for a refused answer". | All three refuse at deadline/stop; no `status="ok"` row for a refused answer; halt returns within kill limit with audit DB locked. |
| 9 Tail repair | `TestLedgerDamage`: `test_torn_tail_cut_failure_refuses`; `test_torn_tail_fsync_failure_refuses`. Kept: valid torn-tail case. | `_reconcile` checks `_cut_to()` result; fsync failure not swallowed; refuse with SEC-12 (`auth_store.py:395,454`). | No `ledger_tail_cut` audit and no shortened chain accepted on failure. |
| 10 Messages | `test_g9_messages`-style catalogue tests per id (`MSG-SEC-11/12/13` resolve to own text, never ACC-01); `test_unknown_msg_id_does_not_fall_back_to_acc_01`; `test_g9_restamp_members`. | Add to kit strings file, then restamp `AutoRAG_v6.4_Agent_Kit.zip`, `MANIFEST.sha256`, `.zip.sha256` in the one G9 kit step (owner kit-step approval; backup first). **SEC-11:** "The sign-in data was made by a different version of this app, so it was not opened. Update the app, or restore a backup made with this version." **SEC-12:** "The sign-in data does not match its safety record, so sign-in is blocked. An admin can repair this with the recovery code." **SEC-13:** "The app could not confirm that your change was saved. Check it, and try again if needed." | `build_v64_bundle.py --check` OK; restamp test green; "wrong password" shown only for a wrong password. |
| 11 Literals | `test_g9_literal` (scanner unchanged) | Replace the four `"MSG-ACC-01"` literals (`auth_store.py:160,199,208,270`) with message-id lookups. | 4/4 clean. |
| 12 Audit JSON | `test_audit_details_keep_caller_key_order` (new); event-hash test; all of `test_g9_ledger_recovery`, `test_egress_and_audit` rerun. | Take G5's line (`2fb79b5`, `audit.py:422`): `json.dumps(safe_details)` WITHOUT `sort_keys` (G9 `audit.py:571` removes it); the event hash keeps `sort_keys` (`audit.py:334`). | Stored text keeps caller order; chain verifies; ledger tests green after merge. |
| 13 One mask | `test_g9_answer_boundary.TestSharedMask`: `test_sql_and_company_api_call_the_same_mask_function`; `test_mask_off_setting_releases_unmasked` (OWN-17); `test_mask_on_masks_nested_keys_and_numbers`. | SQL and company API call `audit.mask_released`, which reads `privacy.mask_customer_data` (default true) (`audit.py:233-237`). | One function; setting honoured. |
| 14 Mutation harness | Harness self-tests: `test_unrelated_failure_is_not_a_catch`; unmutated named test passes first. | `_mutant_dies` accepts only the expected test id + assertion; setup/import/runtime error = invalid (`test_g9_fix1_mutations.py:55`). | Every mutant dies on its expected assertion only. |
| 15 Named limits | None added to the G9 suite (no failing S-B2 test). | `BL-G9-04` in `PROJECT_HQ/BACKLOG.md` + evidence: cut-off ledger end / old DB+ledger pair caught only by the vault counter (log:107) in S-B2; named limit until then. | Stated plainly in G9 evidence. |
| 16 Llama offline | Existing `test_pinned_build_help_lists_the_offline_option` | Report its skip as NOT passed (S1-N); HOLD-G9-7 stays. | No skip counted as pass; only `sendmsg` skip accepted. |

## Mutations
**Rewritten in round 3** (in `test_g9_fix1_mutations.py`): `test_finding_5` (add deadline-check and chunk-check removal, plus SQL and company-API release mutants; undo the new one-lock release); `test_finding_6` (aim at the shared mask function); `test_finding_8` (undo the real timing fix, not a 1 ms child timeout, Sol); harness `_mutant_dies` (row 14).
**New mutants** (undo rows 1-7, 9-13): ledger key derived from session key; no handover entry; recovery without code; code logged; rights not disabled; old data readable after start-again; no version marker; abort without write lock; redo after SEC-13; change_password outside one transaction; torn-tail cut/fsync ignored; messages fall back to ACC-01; four literals back; `sort_keys` re-added; two mask functions.
**NOT rewritten, stay in the proof** (strict harness, same protections): `test_finding_1` (bootstrap DACL), `test_finding_2` (generations never reused), `test_finding_3` (reset ledgered), `test_finding_4` (locked/must-change sessions).

## Review findings table
| Finding | Answer |
|---|---|
| Neon 1 wrong-key test reversed; ledger-seal | fixed: row 1 (kept test, new tests, seal derives from ledger key) |
| Neon 2 steps-behind test rewritten | fixed: row 2 (kept, new `TestOwnerRecovery`; owner auth = code, row 3) |
| Neon 3 / Opus HIGH unlocked abort | fixed: row 6 |
| Neon 4 order, halt delay, no `deadline` param | fixed: row 8 |
| Neon 5 mutation inventory | fixed: Mutations section, row 14 (`test_finding_3` kept; no invented fix-2 mutants) |
| Neon 6 unanswered items | fixed: rows 6, 13; disagree: Opus LOW `validate` cost, S-B owns reader p95 <= 2 s (`07_DECISIONS_LOG.md:99`); DNS (`egress_guard.py:143`), `issue()` after SID change (`auth_store.py:833`): disagree for round 3, tracked OPEN as BL-G9-05 and BL-G9-06 (new BACKLOG rows, not assigned to S1-N) |
| Neon 7 strings path, restamp | fixed: row 10 |
| Neon 8 lockout / token pre-check | fixed: row 7 |
| Neon 9 line numbers, `autorag/` prefix | fixed: header and rows 11 |
| Neon 10 S-B2 test | fixed: row 15 (backlog only) |
| Opus BLOCKER key change lockout | fixed: rows 1, 2 |
| Opus MED halt delay | fixed: row 8 |
| Opus MED abort write fails | fixed: row 6 |
| Opus MED mask ignores setting | fixed: row 13 |
| Opus LOW `_reconcile` cut ignored | fixed: row 9 |
| Opus restore path / version bump / clear message | fixed: rows 2, 5, 10 |
| Opus ledger cut-off/replay | fixed: row 15 (named limit, BL-G9-04) |
| Opus `--offline` | fixed: row 16 |
| Opus F7 native child | disagree: HOLD kept (`BACKLOG.md:36`, `model_adapter.py:180`) |
| Sol blocker N1 older restores | fixed: rows 2-4 |
| Sol major 5/N3 release | fixed: row 8 |
| Sol major password change | fixed: row 7 |
| Sol major mutation evidence | fixed: rows 14, Mutations |
| Sol minor torn tail | fixed: row 9 |
| Sol minor catalogue | fixed: row 10 |
| Sol Finding 1 second-account / SID lifecycle, ACL mask | disagree: second-account/SID lifecycle deferred by the test file itself (`test_g9_windows_lifecycle.py:3`); ACL type/mask verification tracked OPEN as BL-G9-07 (new BACKLOG row) |

## Runs (Luna/Hydrogen, standard user, busy PC)
1. `b5084bb`: new/reversed tests fail as expected; `test_g9_literal` shows 4 violations.
2. After code: full G9 module list x3, mutation proof (unmutated first), concurrency checks (COMMIT auto-rollback + `disable_user`; audit DB locked 5 s vs `halt()`), `build_v64_bundle.py --check`, restamp test, ledger and audit tests after the G5 merge.

**Risks:** recovery is destructive if the code or backup boundary is wrong; the process lock does not prove UI delivery (accepted, ruling 4); cut-off/replay stays open until S-B2 (BL-G9-04).
