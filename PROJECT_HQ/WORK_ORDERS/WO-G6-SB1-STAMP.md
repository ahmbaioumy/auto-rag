---
# WO-G6-SB1 STAMP
PM (gates PM, Opus) approves WO-G6-SB1-plan.md v2 for implementation, 2026-12-22.
Plan sha256: e4d5914bfa89900e701bb02b791c4c918ec8abd84e22e85082928350fc14409b
Base: g6-build d982775 (step 0 green: 10 files, 158 tests, 0 skipped; note: test_config was NOT run in step 0 — the run-G6-files JUnit set has 10 files and no test_config, so any "step 0 passed test_config" claim was wrong).
Reviews: v1 Neon FAIL + claude-alt Sonnet FAIL; v2 Neon verify PASS (no new blocker).
Rulings applied: top PM rulings 2026-12-22 (Q1-Q3, a-e).
Conditions: Phase A pure functions only until G5's item_gate is merged; a missing gate refuses; the 9 G7 files are opened by the runner only and never given to the builder; tests first per step; PROCESS RULE 2; one writer.
---
v3 (2026-12-22): top-PM rulings after Dr.RAG audit 20 applied (keyword mode a/b/c, retrieval.parent_max_words 350, no external evaluation material in the plan + the Desktop-folder rule, chunk range [32,2048] with the model cap as a status row). Neon v3 check PASS. Plan sha256: a371611ca344d31bc476024e813b706541ae7bcaf7ebbc6fdfb7d9f5d2af659d. Builder may start Phase A.
Fix 1 (Dr.RAG audit 22 + PM, 2026-12-22): eb1e0df a57de4f d501bc6 95bbafd 0ce0758 9c6f127 + fix1b 01e2a9b. UNTESTED until the runner.
Fix round 2 (Dr.RAG audit 23): 2ffad2a 915b1d2 79c1eac 949ec53 4125550 + plan-note 68fceca. UNTESTED until the runner.
Fix 2b (Dr.RAG audit 24 + PM, 2026-12-22): 155163c. UNTESTED until the runner.
Fix 2c (OWN-21 round 2 review, 2026-12-22): 53fb16e. UNTESTED until the runner.
Fix 2d (Dr.RAG audit 25 + top PM, 2026-12-22): 1aba8e8. UNTESTED until the runner.
Fix 2e (Dr.RAG audit 26 + top PM, 2026-12-22): 6f4ccfa. UNTESTED until the runner.
Fix 2f (test_config real fault + top PM, 2026-12-22): 4868bfd. UNTESTED until the runner.
Fix 2g (G6 run 3 + top PM ruling 2026-12-22): base a650c79; commit wo-g6-sb1-fix2g-UNTESTED (items a, c, d, e, f; b untouched; g already satisfied by ccd8dd6 + 4a64959). UNTESTED until the runner.
Fix 2h (top PM rulings 2026-12-22: G6 run 4 + the no-user-site rule): base a738706; commit 635a50b (wo-g6-sb1-fix2h-UNTESTED). Items 1-8 applied (no temp.allowed_ids writes, json_each, explicit read tx in finally, exact overlapping-rights assertions, split MSG-DOC-03/MSG-DOC-09 test, PYTHONNOUSERSITE=1 in child env + planted pkg test, drop unused text from grouped_search SELECT, 12 wheels docs, BL-G10-03 & BL-G7-01). UNTESTED until the runner.
Fix 2i (top PM rulings 2026-12-22 (Dr.RAG audit 28)): base 15db553; commit 022b49b (wo-g6-sb1-fix2i-UNTESTED). Items 0-3 applied (f1 mock/_REPO_ROOT imports, embed() moved outside _read_tx with pre/post mode+model_hash check and single retry else MSG-DOC-16, child env allow-list in g1_config.yaml + PYTHONNOUSERSITE=1 forced, BL-G10-03 extended for engine and all other children including llama-server). UNTESTED until the runner.
Fix 2j (G6 run 6 CreateProcessW fix): base ca49b1b; commit b8f43b4 (wo-g6-sb1-fix2j-UNTESTED). Sorted & case-insensitively deduplicated env block (_format_env_block), c_void_p + create_unicode_buffer for lpEnvironment, real kernel32.GetLastError(), added non-secret Windows system vars (SYSTEMDRIVE, OS, PROCESSOR_ARCHITECTURE, NUMBER_OF_PROCESSORS) to child_env_allowlist, added mixed-case & env-block format tests. UNTESTED until the runner.
Fix 2j addendum (top PM hint): base efaad3e; commit aaf432d (wo-g6-sb1-fix2j-b-UNTESTED). Added LOCALAPPDATA to child_env_allowlist for AppContainer redirection; recorded CreateProcessW winerror in _LOG.error and admin record (get_last_launch_failure) while keeping numeric winerror out of user-facing MSG-DOC-12 text; added forced CreateProcessW failure test. UNTESTED until the runner.
Fix 2k (test-only, run 7 fix): base 9dc271a; commit wo-g6-sb1-fix2k-UNTESTED. test_create_process_failure_logs_winerror_and_records_admin_detail_not_user_text mocked ctypes.windll.kernel32 while svc.load() ran, so path_allow GetDriveTypeW returned a MagicMock (non_local_drive); config now loaded before the mock and svc.load patched to return it. No product change, no assert loosened. UNTESTED until the runner.
Fix 2l (test-only, run 8 fix): base 93805a9; commit ea416ea (wo-g6-sb1-fix2l-UNTESTED). In test_g6_f1_prod_embedding.py: completed _minimal_tokenizer_json truncation/padding fields for tokenizers==0.23.3 (matching autorag/tests/fixtures/g6/tokenizer.json) and patched check_forbidden_network_clients -> [] in the two unit tests (and MSG-DOC-03 negative check) that already mock create_ort_session inside engine python-g6. No product change, no assert loosened. UNTESTED until the runner.
