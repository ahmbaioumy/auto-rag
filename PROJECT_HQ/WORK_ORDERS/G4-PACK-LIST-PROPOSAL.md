# G4 pack list: kit proposals (NOT applied; owner approval needed for each)

Written by the G4 fix 2 worker. The approved kit step covered only the pack list (`answerable_metrics`) and the core default of
`answer.metric_ids`. Everything below needs a separate approval. Code uses the marked placeholder until then.

## 1. New message (placeholder in code: `metric_builder.MSG_NO_PACK_LIST`, `_PLACEHOLDER_TEXT`)

- **Id:** `MSG-SEM-17` (admin message, written to the audit row as `admin_notices`; never shown to a user as an answer)
- **Fields:** `{pack_id}`, `{list_key}`
- **Text:** `Pack '{pack_id}' has no list '{list_key}' of the measures that may be answered with a number, so no number is answered. Ask your admin to add the list to the pack or to fill 'Measures answered with a number'.`
- **Test:** `test_g4_fix2.py::ResolveTests::test_the_no_list_message_is_in_the_kit` is a strict xfail. When the id is in the kit it
  passes, strict xfail then fails the run: that is the signal to delete the placeholder and the xfail mark.
- **Unknown id:** reuses the existing `MSG-CFG-03` ("Invalid setting '{config_key}': {detail}"); `detail` is the id. It fits and needs no new text.

## 2. Hard-coded values that need kit keys (deep-read 25; not done, only code that needs no kit file was changed)

| Where | Value | Proposed key | Default |
|---|---|---|---|
| `answer_verifier._PERCENT_UNITS` | pack unit ids `percent`, `ratio` | `language.en.yaml: percent_units` | `[percent, ratio]` |
| `answer_verifier._ANY_COUNT` | unit ids `""`, `count` | `language.en.yaml: any_count_units` | `["", count]` |
| `AnswerCache(max_entries=None)` | no limit today (the parameter exists, nothing passes it) | config `answer.cache_max_entries` (int, Advanced, hover text) | 500 |

The compact-date century (`20\d{6}`) is fixed in code without a kit key: eight digits now count as a date when they are a real calendar day.

## 3. User text that is technical (deep-read 28; kit strings, not changed)

- `MSG-ACC-01`: today "MSG-ACC-01: Access denied for principal." Proposed: "You do not have access to this information. Ask your admin if you need it."
  (`test_g4_engine.py` compares the shown text with the catalogue, so a text change needs no test change; `test_g4_acl.py` checks ids only.)
- `MSG-SEM-03`: the text names `{table_a}` and `{table_b}`. The engine now fills those two fields with the measures' names, so no table name
  is shown. Proposed text without the table fields: "I cannot combine {metric_a} and {metric_b} because there is no confirmed link or compatible completeness between their data."

## 4. Not changed

- Deep-read 27 (`Surface.RESULT_TABLE` is not used by the engine): the engine's answers are single numbers and passages, never a result
  table, so the surface has no caller yet. It stays for the table views (G6/G7). A secret or contact tag on a column still refuses the answer.
- Deep-read 22: the kit restamp (`MANIFEST.sha256`, zip) is done by a runner; backup is `_backup_before_G4_fix2/`.
