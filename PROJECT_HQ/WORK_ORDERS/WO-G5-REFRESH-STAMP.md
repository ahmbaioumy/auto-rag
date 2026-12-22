# WO-G5-REFRESH — PM Plan Stamp

- PM: Opus (G3-finish/G4/G5 PM session), 2026-12-21. Authority: owner agreed the full-project plan and the Lean bar (2026-12-21, via the top PM); owner standing approval for tech steps (PM approves after review).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G5-REFRESH-plan-v2.md`, SHA-256 `7034452510f7587beada33304ed7cdf483e367fb8cc2577457a02683cbd29587` (frozen; changes need a new version and a new stamp). v1 kept for history.
- Tier: F (data, ACL/security, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: plan author GPT Luna (`gpt-6-luna`). Plan challenge GPT Astra (`gpt-6-astra`, different model, owner-allowed same family): v1 BREAKS, 8 GATE-BLOCKING + 2 PLAN-IMPROVEMENT (`run-G5-planchal`). PM rulings: F1, F2, F4, F5, F6, F9, F10 accepted; F3 accepted in full (top-PM ruling: in-flight revoke is a security hole → answer-assembly ACL re-check, GATE-BLOCKING); F7/F8 accepted minimal (bounded retries and multi-schedule richness → BACKLOG; settings-UI save/restart proof carried to G8 because no settings UI exists yet). Verify-only re-check Astra (`run-G5-planverify`): HOLDS, F1–F10 CLOSED, no new blocker.
- PM tech decision: source cursors live in a NEW source-cursor table, committed in the same durable transaction as publication and run status.
- Build lanes (load order GPT → agy → claude-alt → main): S-A contract + source refresh integration; S-B scheduler/settings + integrated proof. Builder per step chosen by PM at dispatch; never review own work; result review = one other-family audit + one result challenge, tagged GATE-BLOCKING/BACKLOG, one fix round, verify-only re-check.
- Data rule: the test harness may WRITE only to the owner's local SQLEXPRESS dummy databases (memory: dummy, use freely); the app connector stays read-only; never company data; `OWNER-SQL-02` (company network) stays carried.
- Gate rules: zero internet; bind 127.0.0.1; zero admin (`OWN-19`); no password in files; affected test modules locally, full suite on CI; never run build_golden.py, run_core_harness.py, build_v64_bundle.py (without --check).
- Order with G4: G5 S-A freezes the shared contract first (plan §S0/contract artifact); G4 integrates against it; G5 closure needs the G4 answer path (or the frozen minimal entrypoint) in the integrated proof.
- Approved to start: S-A now (after G3 push), then S-B.

## Fix 19 rulings (top PM 2026-12-22, Dr.RAG audit 29)
- Known limit (Rule 4): If a hidden value stands ONLY in free text, and nowhere under a hidden field, name, or value key of that source, the app cannot know that it is one (true for every item; not a gap in the walk) — now without the case in Rule 2b (items about a hidden field from non-definition sources such as `sql`, whose text and scalars except `unit`/`grain`/`variant`/`direction` are collected and removed, and the item is marked unusable with `MSG-PRV-01`).
- Backlog: `BL-G5-13` (check `unit`/`grain` values at pack import).
- Changed test lines (`old -> new`):
  - `autorag/tests/test_g5_refresh.py:702` (`test_masking_all_outputs_and_cache_policy_isolation`, starts at `:671`):
    - old: `scope={"source_id": src_id, "column": hidden},`
    - new: `scope={"source_id": src_id, "column": "queue_name"},` (assertions unchanged)
  - `autorag/tests/test_g5_refresh.py:2837` (`test_g5_item_scoped_to_a_hidden_field_loses_the_name_but_stays`):
    - old: `{"text": "Value for customer_id", "row": {"fact": "x"}}`, asserts `parsed[0]["content"]["text"] == "Value for (hidden field)"` and `_assert_hidden_absent(parsed, names=("customer_id",), values=())`
    - new: `{"text": "Most frequent: CedarDesk99", "row": {"fact": "CedarDesk99"}}`, asserts `not parsed[0]["usable"] and parsed[0]["unusable_reason"] == "MSG-PRV-01"`, `parsed[0]["content"] == {}`, `_assert_hidden_absent(parsed, names=("customer_id",), values=("CedarDesk99",))`, and `not res.allowed and res.message_id == "MSG-PRV-01"`. Added twin `test_g5_pack_item_scoped_to_a_hidden_field_stays_and_answers_placeholder` with `source_kind="pack"` asserting it stays usable and answers `"Value for (hidden field)"`.

## Fix 19b rulings (top PM 2026-12-22, Dr.RAG audit 30)
- Commit: `wo-g5-fix19b-UNTESTED` (on top of `29a8bd9` / `5c70b98`).
- Rule 1: `words.fixed` (`unit`/`grain`/`variant`/`direction`) skipped only when its value is a single scalar (`_is_scalar`); dicts/lists under them are collected in both `_collect` and the top-level `not in words.fixed` branch.
- Rule 2/3: `has_hidden_table_form(content, scope, hidden_names, known_fields)` refuses with `MSG-PRV-01` when (a) a hidden field is named anywhere in content or scope AND a list of lists appears anywhere with at least one element that is not a known field name (pure field-name key lists like `knowledge_import.py:329` stay allowed), OR (b) any mapping holds a list of names containing a hidden name plus another flat list of the same length holding anything other than known field names.
- Rule 4: `_collect` treats mapping key text in `words.known` as no value (same as `hidden`).
- Rule 5: `BL-G5-14` added to `PROJECT_HQ/BACKLOG.md` (owner G4, must before the G4 merge).
