# run-alt-night/loop — PLAN (S1). Binding: LOOP-SPEC.md 1-9, PLAN-V3 a, e, f, i, l, m. PM row: PM-AUTHORIZATION-2026-12-23 (run-alt-night/loop).
## Shape
Two new engine modules, no change to the reviewed G4 path except where listed: `engine/loop_tools.py` (periods, cells, tools) and
`engine/answer_loop.py` (loop, finish checks, rendering, release). The loop drives the SAME AnswerEngine object (its gate, connector,
release, audit, entrypoint, catalogue per generation); it never builds a second SQL path.
## Tools (model gives ids only; every id is checked against the catalogue the principal may see; the model never writes SQL)
| tool | input | output |
| find | text | measures (id, name, unit), dimensions (id, words), members (dimension, value) matching the words; member text as DATA |
| query | measure, period, filters[{dimension, member}] | 1 value cell |
| compare | measure, period, compare_to, filters | 2 value cells + 1 difference cell (code computes; direction by code) |
| trend | measure, period, unit(day/week/month), filters | 1 cell per bucket (one certified query per bucket) |
| breakdown | measure, dimension, period, filters | 1 cell per member + separately queried total cell; gap note when parts != total (additive only) |
| explain | measure | name, unit, words, formula over knowledge-layer names (no column, no value) |
| search_documents | text | permitted passages with ids (LOOP-SPEC 6: cause questions) |
| finish | text with {rN.M} | -> checks, rendering, release |
Period forms: today, yesterday, previous_day, this/last_week, this/last_month, this/last_year, YYYY, YYYY-MM, YYYY-MM-DD,
YYYY-MM-DD..YYYY-MM-DD, all; compare_to also same_period_before. Code resolves against `app.today_override` or the engine clock,
week start = `app.week_start`. Overlap = tool error; different length = error unless both are whole months/years (note).
## Per call (server session, never the model): principal from the call; catalogue of the pinned generation; members via
`Catalogue.member_reader(principal)`; `mb.build(... row_filter=gate.row_filter(principal, ...))`; `gate.check(principal, resources)`;
freshness `_stale(handoff)`; rows through `AnswerEngine._release` (= `release_result`, G9); empty/0 value -> visible-row count
(`mb.visible_rows`) -> denied / no data / not defined (division); one audit event per tool call (ids only, cleaned, no values, no thoughts).
## Cells (LOOP-SPEC 1): ref rS.N, measure id/label/unit, filters or all, period, compare period, state value|no_data|not_defined|masked,
kind value|difference, group id (breakdown/trend), newest day with data of the measure's table (condition m).
## Loop state & limits: steps <= `answer.max_llm_calls_per_question`; time <= `conversation.max_answer_sec`; queries <=
`answer.max_queries_per_question` (NEW kit key); schema check of every step {thought, tool, args(JSON)}; one repair message on a bad
call; same tool+args twice = stop; limit/stop = honest message (MSG-LOOP-02/03) + the plain table of cells found so far.
## Finish (LOOP-SPEC 2-4, 6): unknown ref / digit / number word outside refs (member names of referenced cells removed first) = draft
back once with the reason (strings MSG-LOOP-*), then plain table. Per sentence: all-scope words -> only unfiltered cells; member name ->
a cell with that member; increase/decrease words -> a difference cell with that sign, or two cells of one measure (same filters:
later vs earlier period; same period: first vs second ref); highest/lowest -> the max/min cell of one breakdown group; cause-claim
words -> refused unless a passage was searched and cited; cause question + documents + none searched -> back once (MSG-LOOP-06).
Word lists in the language file. Code then writes each {ref} as "measure, filter values, period: value unit" (av._shown/_unit_word).
SECOND CHECK (LOOP-SPEC 8): `av.verify` per rendered statement against its own ClaimRecord (so same measure + different filters
is checked cell by cell) and `av.verify` of the remaining prose with no claim (no number allowed). Then `engine._entry.recheck_before_release`,
`pg.release` (masking / hidden names / rights again, never cached), `engine._record` audit.
## Reused (file:line): answer_engine.release_result 237, plan_origins 215, AnswerEngine._release 858, _prepare 476, _stale 706,
_permitted_passages 712, _clean 301, _record 897, _write 910, Answer 100; metric_builder.build 347 (group_by for breakdown),
visible_rows 369; metric_guards Filter 163, Decision.sql 197, _table_node 242, _quote_reserved 270; answer_verifier ClaimRecord 122,
_shown 170, _unit_word 185, verify 433, _patterns 56; policy_gate.release / row_filter / check / lets_no_row; text_route.search;
language.load; model_adapter.LocalModelAdapter.complete_json 447 (grammar-constrained JSON on llama-server); config get/engine_setting.
## New and why no library: the loop is ~300 lines of control flow on our own guarded tools; LangChain/LlamaIndex/smolagents agents
bring their own SQL/tool layers, network clients and prompt stacks that bypass our gate, release and verifier, and add unreviewed
dependencies (offline vendoring + licence). Vanna/Chainlit archived (decision e). JSON-schema check is hand-written (stdlib only) to
avoid a new dependency; the step schema is 3 string fields + per-tool arg dicts.
## Kit (git = backup; rebuild postponed): language.en.yaml +increase_words, decrease_words, highest_words, lowest_words,
cause_question_words, cause_claim_words; strings.en.yaml +MSG-LOOP-01..09; config.schema.yaml/default.yaml +answer.max_queries_per_question.
## Thinking (LOOP-SPEC 9, S7): interface only — `ThinkingPolicy.effective(user_choice)` (switch off = admin value, capped at max) and
`LoopResult.thoughts` kept apart from text/audit/cache; no page, no setting yet (KIT list).
## Tests (S8): `test_loop_control.py` with a SCRIPTED model (control flow only, marked), red tests of LOOP-SPEC incl. injection member;
`test_loop_real_model.py` skipped unless AUTORAG_LOOP_MODEL_URL points to the GitHub llama-server.
## Risks: per-bucket trend queries are not one snapshot (condition i: total re-read at end only for breakdown); small model may not
follow the protocol (then honest limit answer); verifier may reject some correct renderings (then plain table / refusal, never a wrong number).
