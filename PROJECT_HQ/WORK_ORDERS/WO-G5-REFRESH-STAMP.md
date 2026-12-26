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

## Top PM rulings 2026-12-22 (stamp notes only, no plan edit)
- D1/D2/D3 privacy rulings, limits (exit items 1, 3, 4, 7 now; 2, 6, 8 named limits; 5 HMAC with the vault key if G9 fits), G5 kit step (`release_check_min_length`, range 1-4, default 4, HARD max 4; AND the new message for a refused refresh: "A field was hidden while the data was being read, so this refresh was not saved. Please refresh again.", next free id at the kit step), watermark rule, scheduler_cli proof items on real fields, "refused after hide -> auto re-refresh once, then admin message", `OWN-25` admin confirmation (own item after the G5 merge): see `07_DECISIONS_LOG.md`.
- Neon audit also checks that the normal source set-up gives the positive clean proof itself + an end-to-end clean-source test, no fixture marks a source clean that holds a customer field, no expected answer changed, and the two-refreshes-in-a-row test exists; then a fresh Astra diff re-check.
- Merge rules: G5 merges only after its first test run + Neon (8 changed assertions + watermark fields) + fresh Astra; not before G3 CI green (now green); before its final proof run it takes in master (after the 2026-12-22 docs commit), then full suite once, push, CI. Order after G3: G5 gets the test slot before G4/G9. Proof-JSON deletion at `prove_g5_refresh.py:561` is by design; never commit it.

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

## Fix 19c (PM decision 2026-12-22: Opus attack findings + K1/K2; author claude-alt Opus, owner exception until 2026-12-25)
- Commit: `01c30cc` `wo-g5-fix19c-UNTESTED` (on top of `0855095`). Rulings unchanged (18c 1-4 as refined by fix19 1-5 and fix19b 1-2).
- K1: generated test trees hold no list of lists; a refusal of a non-table shape is a failure; per-shape count of seeds that reached their check must equal all seeds of that shape; 30 shapes x 15 seeds.
- K2: ONE `sensitive.name_list()` (strings or name entries) used by both table checks; flat values beside names as entries, or beside >= 2 field names in the scope, are refused.
- Finding 1 (must-fix): field names the walk treats as names (`known`) never come from an item about a hidden field (`_split_ready_items`); `selected` unchanged.
- Finding 2 (must-fix): pack/definition item about a hidden field keeps only `text` and single-scalar unit/grain/variant/direction.
- Findings 3, 4, 5, 6, 7 (same length, anywhere), 9, 10: fixed (scope siblings collected; walk uses the display redaction's name test; entry about a hidden field via any direct string value; mixed row lists; technical keys skip only scalars; data item about a hidden field loses subject/additivity, id becomes `<source>-h<n>`).
- Backlog: `BL-G5-15` (finding 7 different length), `BL-G5-16` (finding 8), `BL-G5-17` (finding 11), `BL-G5-18` (finding 12), `BL-G5-19` (finding 4 qualified names).
- Changed test lines (`old -> new`, `autorag/tests/test_g5_gate_in.py`; no assert removed or loosened):
  - `_rand_tree(rng, depth)` -> `_rand_tree(rng, depth, *, lists_of_lists=True, in_list=False)` (default draws unchanged).
  - generated test: seeds `_SEEDS` (300) / `seed % 21` -> `_GEN_SEEDS` (450) / `seed % 30`; trees `_rand_tree(rng, 4)` / `(rng, 3)` -> same with `lists_of_lists=False`.
  - shape 13 input: 2 entries -> 4 entries (3 x `{"name": "fact", ...}` + the hidden entry), so it is longer than any random list.
  - shape 15 input: `top_key = rng.choice(["text", "row", "meaning"])` -> `top_key = "text"` (Rule 2a keeps only `text`; row/meaning under pack are now shape 22, value must be gone).
  - refusal handling: `except GateRefused: if shape == 15 or message != MSG-PRV-01: fail; continue` (a refusal counted as pass) -> any refusal of a non-table shape = failure; `failures.append((seed, shape))` -> `(seed, shape, why)`; added `assert reached == expected`.
  - `test_generated_short_fixed_words_and_schema_type_never_block_an_answer_word`: `"extra": _rand_tree(rng, 3)` -> `_rand_tree(rng, 3, lists_of_lists=False)` (the fix19b table rule could refuse the planted `ent` + a random list of lists; asserts unchanged).
- Probable pre-existing break (not changed, sent to PM per Rule 3): `test_g5_refresh.py:1942` (sql item, scope column `customer_email` hidden) asserts `warm.allowed`; since fix19 Rule 2b such an item is unusable with MSG-PRV-01.

## Fix 19d (tests only)
- Commit: `32c4eb9` `wo-g5-fix19d-tests-UNTESTED` (on top of `7f3fbad`). Dr.RAG audit 31 covered by fix19c. Top PM ruling: YES to (1) + B, no engine change, asserts unchanged; conditions: 1) `_privacy_world` gets a `source_kind` parameter + one sql twin [file]+[loader] (MSG-PRV-01, empty answer, no evidence ids, "customer_email" nowhere); 2) the refusal tests sharing `_privacy_world` and :1925 must refuse because of the CLASSIFICATION (assert recorded state/reason or all items usable); 3) B: masking test content gets "value": "Queue", the no_values test stays.
- Changed test inputs (`old -> new`, `autorag/tests/test_g5_refresh.py`): masking test content `{"text": f"Customer {hidden} owns queue"}` -> `{..., "value": "Queue"}`; `_privacy_world` item source `kind="sql"` -> `kind=source_kind` (new parameter, default `"pack"`); `test_new_source_with_customer_field_no_hidelist_refused_incl_cache_hit` item source `kind="sql"` -> `kind="pack"`; three tests unpack `_, _, orch` -> `_, store, orch` to read the classification.
- Added asserts only (none removed or changed): empty hide list, complete hide list, per source, warm cache second half, :1925 -> stored items all usable + classification state/sensitive field (per source: `src_b` state `unknown`, reason `not_classified`). New test `test_g5_fully_covered_sql_source_item_about_the_hidden_field_refuses` [file]+[loader].

## Fix 19e (Neon final read on 78e9c07: 2 blockers)
- Commit: `89550cb` `wo-g5-fix19e-UNTESTED`. B1: `item_gate._gate_one` applies the Rule 2b emptying (subject "", additivity None, id `<source>-h<n>`, unusable MSG-PRV-01) also when the split step already decided it (item arrives `usable=False, unusable_reason=MSG-PRV-01`), so it no longer depends on whether the content's name entry was stripped. B2: `sensitive._scope_names` returns `_element_name(v)`. No existing assert removed or changed. Test changes: `_through_the_gates` gains `**item_fields` (defaults unchanged); generated test `_GEN_SHAPES` 30 -> 31 (shape 29 branch `else` -> `elif shape == 29`, new shape 30; the shape-14 check now also covers 30).

## Fix 19f (PM APPROVAL: G5 PM 2026-12-22 23:05, same-cause fix of Neon blocker B1 / fix19e 89550cb, from Dr.RAG audit 33)
- Allow-list emptying in `item_gate._refused_item` (called from `item_gate._gate_one`): keeps only `scope["source_id"]` (if present), position `item_id` (`f"{source_id}-h{ordinal}"`), `usable=False`, `unusable_reason=MSG-PRV-01`, `source.kind` (cleaned), `version`, required fixed-enum/invariant app fields (`authority`, `owner`, `traceable`), and recomputed hashes (`content_sha256`, `provenance.item_sha256`). Every other field gets its empty form from `ITEM_RULES`, `SOURCE_RULES`, `PROVENANCE_RULES`, `GRAIN_RULES` (and `INPUT_RULES` via empty `inputs=[]`). Pack/definition items unchanged.
- No existing assert removed or changed. Added tests in `autorag/tests/test_g5_gate_in.py`: `test_refused_item_allow_list_leaks_no_free_text_field_after_publish`, `test_pack_item_keeps_its_fields_across_all_free_text_rules`, `test_empty_value_covers_every_gate_rule_kind`.

## Fix 19g (PM APPROVAL: top PM 2026-12-22, after RUN 20 on 252011d)
- `item_gate._empty_value` now returns a non-required field's own default (`get_default(call_default_factory=True)`) when empty (`None`, `""`, `[]`, `{}`, `()`, or `False` for `_APP`), and raises `GateRefused(MSG-PRV-01)` for any non-empty default; fixes `content_sha256: str = ""` failing Pydantic validation (`MSG-KNW-52`, 12/13 RUN 20 failures).
- `test_empty_value_covers_every_gate_rule_kind` now builds and `model_validate`s real `Grain`, `ItemSource`, `InputHash`, `Provenance`, and `KnowledgeItem` models and checks that non-empty defaults (`version`, `traceable`, `usable`) raise `GateRefused`.
- `test_pack_item_keeps_its_fields_across_all_free_text_rules[scope]` updated per fix19c Finding 3 ("scope siblings collected"): `ITEM_RULES.scope` sibling is asserted absent in `[scope]` and present in `[content]`.

## FINAL REVIEW 2026-12-23
- tests on e1c4e5b gate_in 97, gate_out 22, refresh 112, 0 skips (run-G5-files21-top); Neon PASS; Astra: old blocker closed, new point overruled because rule 1 lets the whole word list stay for KEY text and 2c speaks of CONTENT (BL-G5-21).

- GitHub CI compatibility fix (2026-12-23): neutralized core purity terms, fixed the engine-setting test patch recursion, and allowed the G5 dummy-database proof in the proof-override isolation test.
