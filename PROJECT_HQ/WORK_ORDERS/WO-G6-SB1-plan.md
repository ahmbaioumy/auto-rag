# WO-G6-SB1 Plan v3 — Offline Parsers, Tokenizer/Word Cutting & ONNX Embedding

- **Base:** `g6-build` @ `d982775` (Step 0 green: 10 files, 158 tests, 0 skipped). Backups: `WO-G6-SB1-plan-v1.ccb70303.bak.md`, `WO-G6-SB1-plan-v2.e4d5914b.bak.md`.
- **Guardrails:** Offline only (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `PIP_NO_INDEX=1`, zero network clients); `127.0.0.1` loopback only; standard-user only; **do not open any folder on the Desktop outside the g6 worktree and the wheels folder**; **OWN-10** (`config.schema.yaml` + `default.yaml` + `G6-MANUAL-DRAFT.md`; `test_literal_scan.py` on all touched engine files).

---

## Seam & Phase Ordering (Phase A Pure Functions vs Phase B `item_gate`)

Documents must pass through G5's `item_gate.gate_in(items: Sequence[KnowledgeItem], *, source_id, hidden_names, record)` (`g5-build:autorag/engine/item_gate.py:139-148`) — **never** a second copy of privacy logic.
- **Phase A (Pre-G5 Merge, Steps 1–7):** Builds **PURE functions only** (`extract`, `cut`, `embed`), which store nothing. `ingest_file` (`doc_ingest.py:212`) and `DocIndex.add` (`doc_index.py:87`) remain **unchanged** until Phase B. If any composed helper exists earlier, `gate` is a **required keyword-only argument with no default**, and a missing gate **refuses** (`GateRefused` / `MSG-PRV-01`, never passes text through).
- **Phase B (Post-G5 Merge, Step 8):** Wires `ingest_file` / batch pipeline to `item_gate.gate_in` over structured `KnowledgeItem` records (recomputing `content_sha256` after gating) and **replaces** `SensitivePolicy.mask_text` in `doc_ingest.py:227-230` — never kept as a second copy.

---

## Phase A — Pre-G5-Merge Deliverables (Tests First)

### Step 1 — Pure Extractors + Builder Synthetic Fixtures (DOCX / PDF / XLSX)
- **Builder fixtures:** Builder creates its own small synthetic fixtures in `autorag/tests/fixtures/g6/` (3 DOCX, 3 PDF, 3 XLSX). No external Desktop corpus folders are opened.
- **Files:** `autorag/engine/doc_ingest.py` (pure `extract_document`), `autorag/engine/appcontainer_worker.py`, `autorag/config/g1_config.yaml` (`text_extensions` + `.docx`, `.pdf`, `.xlsx`), `autorag/tests/fixtures/g6/`. Note: `python-docx`/`lxml`, `openpyxl`/`et_xmlfile`, `pypdfium2` are already staged in `requirements-ci.txt` and `offline_manifest.json`.
- **Scope:** Locked `lxml` flags (`no_network=True, resolve_entities=False, load_dtd=False, dtd_validation=False, huge_tree=False`); XLSX hidden-sheet/row exclusion, merged-range anchors, `None` never `0`, uncached formulas refuse numeric claims; fail closed (`MSG-DOC-01`/`02`/`04`/`05`).
- **Tests first (`autorag/tests/test_g6_docs.py` + `test_literal_scan.py`):** `test_pure_extract_docx_pdf_xlsx_synthetic_fixtures`, `test_lxml_xxe_external_link_blocked`, `test_xlsx_hidden_merged_none_and_uncached_formula_safety`, `test_corrupt_encrypted_image_only_refuse_fail_closed`.
- **Exit:** All synthetic/hostile/refusal tests pass inside AppContainer.

### Step 2 — Kit Text, Live `retrieval.chunk_*` / `parent_max_words` Schema & `MSG-DOC-08` Callers
- **Files:** Backup to `_backup_before_G6/` first, confirm `ALLOWED`/`RESTRICTED` status, then update `config/strings.en.yaml` (`MSG-DOC-08` L515 `{setting}` + `{path}`; new free ID `MSG-DOC-13` `{words}`/`{max_words}`), `config/config.schema.yaml` (`retrieval.chunk_max_tokens` L2668 default `128`, range `[32, 2048]`; `retrieval.chunk_overlap_tokens` L2681 default `16`, max `< chunk_max_tokens`; new `retrieval.parent_max_words` default `350` with matching help), `config/default.yaml`, `PROJECT_HQ/WORK_ORDERS/G6-MANUAL-DRAFT.md`, `autorag/engine/config.py` (L569, 575, 659, plus save-time model cap refusal), `doc_index.py` (L182), `embedding_adapter.py` (L90, 102, 174), `path_allow.py`; restamp/check via `build_v64_bundle.py --check`. (`lxml`/`libiconv` `BL-G10-01` remains a pre-G10 paper check.)
- **Scope:** `embedding_max_tokens` is **dropped**; the real cap comes from the installed model (`tokenizer.json`), is shown to the admin as a computed status row, and a save of `chunk_max_tokens` above it is refused with a clear message. `MSG-DOC-08` names the refused setting across all 5 callers.
- **Tests first:** `test_check_kit.py` (`test_kit_manifest_and_schema_valid`), `test_g6_path_allow.py` (`test_msg_doc_08_names_refused_setting_all_callers`), `test_config.py` (`test_retrieval_chunk_defaults_128_16_parent_350_words_and_save_above_model_cap_refused`, `test_strings_msg_doc_13_free_and_valid`).
- **Exit:** `build_v64_bundle.py --check` & `test_check_kit.py` pass; save above model cap refuses clearly; all 5 `MSG-DOC-08` callers pass `{setting}` + `{path}`.

### Step 3 — `onnxruntime` + `tokenizers` (`--no-deps`) Direct Runtime & Pad Fix
- **Files:** `autorag/engine/embedding_adapter.py` (L257–258), `autorag/config/g1_config.yaml` (L391 `max_seq_length` synced to verified `tokenizer.json`), `autorag/requirements-nodeps.txt`.
- **Scope:** Read `padding.pad_id` (`1`), `padding.pad_token` (`"<pad>"`), and `truncation.max_length` (`128`) from the **pinned, SHA-256-verified `tokenizer.json`** (fail closed `MSG-DOC-03` if missing; never read unpinned `tokenizer_config.json`; never expose as admin setting). Configure truncation/padding **once at load time**, not per `embed()` call.
- **Tests first (`autorag/tests/test_g6_f1_prod_embedding.py` + `test_literal_scan.py`):** `test_tokenizers_no_deps_offline_without_hf_hub`, `test_embed_batch_padding_varied_lengths_matches_single_vectors`, `test_load_time_truncation_128_from_pinned_tokenizer_json`, `test_no_fastembed_or_network_clients`.
- **Exit:** Varied-length batched embeddings match single-item vectors; `max_length=128` enforced from pinned `tokenizer.json`.

### Step 4 — Model-Tokenizer 128-Token Cutting, Parents, Vectors & ACLs
- **Files:** `autorag/engine/doc_ingest.py` (pure `cut_passages_and_pieces`), `autorag/engine/doc_index.py` (vector blob storage, NumPy cosine search, FTS5+vector RRF, parent-grouped search & `parent_text(parent_id, principal)`), `autorag/config/g1_config.yaml` (OWN-10 internal constants: table names, piece-ID separator).
- **Scope:**
  - Cut parents (`<= parent_max_words=350` words, **never crossing a section or sheet border**) from gated text, and cut pieces (`<= chunk_max_tokens=128` model tokens **including special tokens** `<s>`/`</s>` and capped heading prefix) when a verified model is present.
  - **Keyword search without a model (explicit mode recorded & shown, no silent fallback):**
    - **(a) No usable model AND no meaning index yet** (missing, incomplete, or hash fails): take documents in with pieces cut by **WORDS**; record index mode `"words"` and show an admin status row; keyword search with ACL works; refuse meaning search with `MSG-DOC-03`/`MSG-DOC-09`; a model failing its hash is **never loaded, and neither is its tokenizer**.
    - **(b) Meaning index exists and model goes missing/damaged:** keep the index and keyword search on it; new and changed text waits with a clear admin notice; deletions, exclusions, and rights (ACL) changes take effect at once.
    - **(c) Usable model arrives or returns:** from (a) → full re-read through Step 6 atomic swap; from (b) → catch up waiting documents if model hash matches, else full re-read; **never both modes in one index**.
  - **ACL:** Apply `may_see(principal, ...)` pre-filter on **both** FTS5 and vector candidates **before** parent grouping; `parent_text` / grouped hits never expose text from any piece the principal cannot see (`MSG-DOC-11`).
- **Tests first (`autorag/tests/test_g6_docs.py` + `test_literal_scan.py`):** `test_pieces_incl_special_tokens_never_exceed_128`, `test_parent_350_words_never_crosses_section_or_sheet_border`, `test_keyword_mode_a_no_model_cuts_by_words_and_never_loads_bad_hash`, `test_keyword_mode_b_existing_meaning_index_keeps_search_waits_new_applies_deletes_acl`, `test_keyword_mode_c_model_returns_full_reread_or_catchup_never_mixed_modes`, `test_vector_and_fts5_rrf_grouped_by_parent_after_acl_prefilter`, `test_parent_with_mixed_role_pieces_and_deny_role_never_leaks_restricted_piece`.
- **Exit:** Zero pieces `> 128` tokens (incl. special tokens) in token mode, parents (`350` words) respect section/sheet borders, modes (a)/(b)/(c) work without mixing, and mixed-role/deny-role ACL tests pass.

### Step 5 — Over-Limit Question Refusal (`MSG-DOC-13`, Words, Docs Only)
- **Files:** `autorag/engine/doc_index.py` (query gate), `autorag/engine/embedding_adapter.py` (token count incl. special tokens).
- **Scope:** Count query tokens **including special tokens** (`128` limit). If over limit on a **document search**, refuse with `MSG-DOC-13` (`{words}`, `{max_words}` via `floor`). Pure **data questions** of the same length proceed unaffected.
- **Tests first (`autorag/tests/test_g6_docs.py`):** `test_doc_question_over_128_incl_special_tokens_refuses_msg_doc_13_in_words`, `test_data_question_same_length_succeeds_unaffected`.
- **Exit:** Document search over limit refuses with `MSG-DOC-13` in words; pure-data question succeeds.

### Step 6 — Always Re-Read & Atomic Index Swap
- **Files:** `autorag/engine/doc_index.py` (`index_meta` storing source path, content hash, chunk/parent settings, and adapter/pad-fix version), `autorag/config/g1_config.yaml`.
- **Scope:** Drop `reembed_on_chunk_change`. **Always re-read** on index refresh/rebuild; block mixed-size incremental `add()` calls; build new index in shadow tables/file so **the old index keeps answering until the new one is complete** (atomic swap; interrupted swap leaves old index intact).
- **Tests first (`autorag/tests/test_g6_docs.py`):** `test_always_reread_atomic_swap_old_index_answers_until_complete`, `test_interrupted_swap_leaves_old_index_intact`, `test_mixed_size_incremental_add_rejected`.
- **Exit:** Old index serves queries during rebuild, survives interrupted swap, and rejects mixed-size `add()`.

### Step 7 — Per-Format & Embedding Measurements (Evidence Only)
- **Files:** `autorag/proofs/g6_sb1_measurements.py`, `PROJECT_HQ/WORK_ORDERS/G6-DEP-EVIDENCE/sb1_measurements.json`.
- **Scope:** Run as standard user; record wall-clock ms, **native peak RSS** (`PeakWorkingSetSize` / `psutil` RSS, not `tracemalloc`), output sizes, and machine + tool versions per format (DOCX/PDF/XLSX) and ONNX embedding (no invented targets).
- **Tests first (`autorag/tests/test_g6_supporting_evidence.py`):** `test_sb1_measurements_record_native_rss_time_size_and_versions`.
- **Exit:** `sb1_measurements.json` generated offline with native RSS, time, size, and environment versions.

---

## Phase B — Post-G5-Merge Deliverable

### Step 8 — Wire `item_gate.gate_in` & Retire `SensitivePolicy.mask_text`
- **Files:** `autorag/engine/doc_ingest.py`, `autorag/engine/doc_index.py`, `autorag/engine/item_gate.py` (merged from `g5`).
- **Scope:** Require `gate_in` (no default; missing gate raises `GateRefused`/`MSG-PRV-01`) in `ingest_file` over `KnowledgeItem`s, recomputing `content_sha256` after gating, and **delete/replace** the `SensitivePolicy.mask_text` path (`doc_ingest.py:227-230`) so only one privacy path exists.
- **Hidden names & values for documents:** Because documents have no database columns of their own, `item_gate.gate_in` receives `hidden_names` from the configured SQL/knowledge hidden column list (`sources.hidden_columns` / `knowledge` hidden schema names) to scrub matching identifier names in document text, file names, and section labels, plus `hidden_values` from `SensitivePolicy` (customer PII patterns and configured sensitive values when `privacy.mask_customer_data` is enabled) so no hidden column name or customer value can survive into `GatedDocument`, `CutResult`, or the index.
- **Tests first (`autorag/tests/test_g6_docs.py`):** `test_ingest_fails_closed_when_gate_missing`, `test_documents_route_through_item_gate_and_mask_text_removed`, `test_gated_parent_text_excludes_pii_before_storage`.
- **Exit:** Missing gate fails closed, `item_gate.gate_in` governs all document items, and zero duplicate masking remains.

---

## Review Findings Disposition

| Review & # | Disposition | Where in v2 / Evidence |
|---|---|---|
| Neon #1, Sonnet #1 | **fixed** | Seam & Step 8: Phase A pure functions only; `ingest_file`/`DocIndex.add` unchanged; required kw-only gate; `mask_text` replaced in Phase B; fail-closed test added. |
| Neon #2, Sonnet #3 | **fixed** | Step 2: uses live `retrieval.chunk_*` keys (`128`/`16`, range `[32, 2048]`, `parent_max_words=350`), updates `default.yaml` & `G6-MANUAL-DRAFT.md`; drops `embedding_max_tokens`. (Disagree with Neon's `512`/`96` piece-vs-parent proposal: PM rulings lock `chunk_max_tokens` <= model cap `128`, range `[32, 2048]`, and `parent_max_words=350`.) |
| Neon #3, Sonnet #2 | **fixed** | Step 1 & Guardrails: external evaluation material removed from the plan (PM-held runner brief); builder creates synthetic fixtures + `lxml` hardening + XLSX safety + AppContainer + refusal tests; Desktop folder rule added. |
| Neon #4, Sonnet #5 | **fixed** | Step 4: vector blob storage, NumPy cosine search, RRF fusion, pre-filter ACL on both FTS5 & vectors, `parent_text` ACL-checked from gated text, mixed-role/deny-role tests. |
| Neon #5, Sonnet #7 | **fixed** | Step 3: `pad_id`/`pad_token`/`max_length=128` read from pinned `tokenizer.json`, set once at load time, `g1_config.yaml:391` synced; varied-length batch test added. |
| Neon #6 | **fixed** | Step 2: all 5 `MSG-DOC-08` callers updated (`config.py`, `doc_index.py`, `embedding_adapter.py`); backup `_backup_before_G6/` + `build_v64_bundle.py --check`. |
| Neon #7 | **fixed** | Step 5: `MSG-DOC-13` uses `{words}`/`{max_words}` (`floor`), applies to doc search only; pure-data negative test added. |
| Neon #8, Sonnet #6 | **fixed** | Step 6: drops `reembed_on_chunk_change`; always re-reads, stores path/hash/pad-fix version, blocks mixed-size `add()`, old index serves until atomic swap; interrupted-swap test added. |
| Neon #9 | **fixed** | Guardrails & Steps 1, 3, 4: `test_literal_scan.py` + `g1_config.yaml` constants required. |
| Neon #10, Sonnet #9 | **fixed** | Step 7: native peak RSS (not `tracemalloc`), machine & tool versions, standard-user run. |
| Neon #11 | **fixed** | Steps 1–8: all missing failing-first tests added. |
| Sonnet #4 | **fixed** | Step 4: keyword search without a model works explicitly via modes (a)/(b)/(c) with recorded `"words"` mode + admin status row (never silent, never mixed). |
| Sonnet #8 | **fixed** | Step 2: kit backup + `ALLOWED`/`RESTRICTED` check + `MSG-DOC-13` free-ID test + `test_check_kit.py` / `build_v64_bundle.py --check`. |

### v3 Changes (Dr.RAG Audit 20 Rulings)
1. **Keyword search without a model (a/b/c):** Step 4 (scope + 3 tests replacing `test_keyword_only_no_model_refuses_no_whitespace_fallback`).
2. **Parent size in words (`retrieval.parent_max_words`, default `350`):** Step 2 & Step 4 (`parent_max_tokens` removed everywhere).
3. **External evaluation material removed from the plan (PM-held runner brief):** Guardrails (Desktop folder rule) & Step 1 (builder synthetic fixtures only).
4. **`chunk_max_tokens` range `[32, 2048]` + save above model cap refused:** Step 2 (schema, `config.py`, computed status row, and test).

## Risks
1. **G5 merge timing:** Phase B (Step 8) waits on `g5` `item_gate` merge; Phase A pure functions avoid blocking Steps 1–7.
2. **Existing `test_g6_docs.py` offsets:** Switching from whitespace chunking to model-tokenizer cutting (`<= 128` incl. special tokens) will require updating offset/token expectations in existing tests.
3. **Kit restamp:** `strings.en.yaml`, `config.schema.yaml`, and `default.yaml` edits require `_backup_before_G6/` and `build_v64_bundle.py --check` coordination.
