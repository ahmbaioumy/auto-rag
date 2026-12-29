# WO-G6-SB1 Implementation Plan — Offline Document Parsers, Token-Aware Chunking & ONNX Embedding

- **Base:** `g6-build` @ `d982775` (Step 0 green: 10 files, 158 tests, 0 skipped).
- **Guardrails:** Offline only (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `PIP_NO_INDEX=1`, zero network clients); `127.0.0.1` loopback only; standard-user only (zero admin/IT); **OWN-10** (every new numeric knob is an admin setting in `config.schema.yaml` with default + `help` text; no magic numbers in code).

---

## Seam & Ordering: Phase A (Pre-G5 Merge) vs Phase B (Post-G5 Merge)

Documents must pass through G5's `item_gate` (`gate_in`) — **never** a second copy of privacy/PII/sensitive-data logic. Because `item_gate` currently exists only on the unmerged `g5` branch, work is ordered into two phases without stub-free `xfail-until-merge` placeholder tests:
- **Seam:** `autorag/engine/doc_ingest.py` exposes `DocumentGateFn = Callable[[str, dict[str, Any]], GateResult]` (or accepts `gate_in` directly once G5 lands) between text extraction (`read_supported_text` / parsers) and chunking/indexing (`doc_index.py`).
- **Phase A (Pre-G5 Merge — build & test now):** Steps 1–7 below (kit text/schema updates, 9 sample-file parser validation, `embedding_adapter.py` pad fix + offline `tokenizers` `--no-deps` proof, model-tokenizer 128-token piece cutting with parent passage & ACL inheritance, over-limit question refusal, re-embed config-change detection, and format/embedding measurements).
- **Phase B (Post-G5 Merge — waits for G5 merge to `master`/`g6-build`):** Step 8 below (wire `ingest_file` / batch pipeline to G5's real `item_gate` `gate_in`, remove any pre-merge temporary seam parameter default if superseded, and run end-to-end gated ingestion + privacy-no-bypass tests).

---

## Phase A — Pre-G5-Merge Deliverables (Tests First)

### Step 1 — Kit Text & Schema Updates (`MSG-DOC-08`, Chunk-Text, OWN-10)
- **Files:** `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/strings.en.yaml` (L515 `MSG-DOC-08`, plus new `MSG-DOC-13` for over-limit question), `config/config.schema.yaml` (L2668 `chunk_max_tokens`, L2681 `chunk_overlap_tokens`, new `doc_ingest.parent_max_tokens` / `embedding_max_tokens=128` / `reembed_on_chunk_change`), `autorag/engine/path_allow.py`, `autorag/engine/config.py`, plus kit backup + `MANIFEST.sha256` restamp (`check_kit.py`).
- **Scope:**
  - Fix `MSG-DOC-08` (`strings.en.yaml:515`) so it names the refused setting (`{setting}` + `{path}`) instead of always saying `"embedding model folder"`.
  - Add `MSG-DOC-13` (`strings.en.yaml`) for truthful `"question too long"` refusal (includes `{tokens}` and `{limit}`; zero hard-coded text in Python).
  - Apply kit chunk-text updates (`config.schema.yaml` defaults + help text per OWN-10; LGPL compliance note for `lxml`/`libiconv` `BL-G10-01` remains a paper check before G10, not executed now).
- **Tests first:**
  - `autorag/tests/test_check_kit.py` (`test_kit_restamp_and_check_kit_passes`)
  - `autorag/tests/test_g6_path_allow.py` (`test_msg_doc_08_names_refused_setting_for_doc_and_model_paths`)
  - `autorag/tests/test_config.py` (`test_g6_sb1_own10_settings_have_defaults_and_help`)
- **Exit criterion:** `check_kit.py` passes with updated `MANIFEST.sha256`, `MSG-DOC-08` renders the refused setting name, and all new OWN-10 keys validate with defaults and help text.

### Step 2 — 9 Sample Files Opened First (DOCX / PDF / XLSX Parsers)
- **Files:** `autorag/engine/doc_ingest.py` (`read_supported_text` + parser dispatch for `.docx` via `python-docx`+`lxml`, `.xlsx` via `openpyxl`+`et_xmlfile`, `.pdf` via `pypdfium2`), `autorag/tests/fixtures/g6/` (9 sample files: 3 DOCX, 3 PDF, 3 XLSX).
- **Scope:** Open all 9 sample files first inside the existing AppContainer / parser boundary; extract plain text and pass to piece generation. Fail closed (`MSG-DOC-01`/`02`/`04`/`05`) on unsupported, scanned-image, oversized, or unreadable files.
- **Tests first:** `autorag/tests/test_g6_docs.py`:
  - `test_sample_docx_3_files_open_text_and_pieces`
  - `test_sample_pdf_3_files_open_text_and_pieces`
  - `test_sample_xlsx_3_files_open_text_and_pieces`
- **Exit criterion:** All 9 sample files across all 3 formats (DOCX, PDF, XLSX) open, yield non-empty extracted text, and produce valid pieces.

### Step 3 — `onnxruntime` + `tokenizers` (`--no-deps`) Direct Runtime & Pad Bug Fix
- **Files:** `autorag/engine/embedding_adapter.py` (L258 `enable_padding`), `autorag/requirements-nodeps.txt` (`tokenizers==0.23.3`), `autorag/manifests/offline_manifest.json`.
- **Scope:** Fix `OnnxEmbeddingAdapter.embed()` (`embedding_adapter.py:258`) where `enable_padding(pad_id=0, pad_token="")` uses an empty pad token instead of the model's real pad token/ID from `tokenizer_config.json` / `tokenizer.json`, causing padding corruption on batched inputs. Prove `onnxruntime` + `tokenizers` (installed `--no-deps`, no `fastembed`, no `huggingface_hub`) import and embed offline.
- **Tests first:** `autorag/tests/test_g6_f1_prod_embedding.py`:
  - `test_tokenizers_no_deps_imports_and_runs_offline_without_hf_hub`
  - `test_embed_batch_padding_bug_fixed_matches_single_item_vectors`
  - `test_no_fastembed_or_network_clients_importable`
- **Exit criterion:** `tokenizers` + `onnxruntime` import and produce deterministic L2-normalized vectors offline with zero `huggingface_hub`/`fastembed` dependency, and batched padded embeddings match single-text embeddings within float tolerance.

### Step 4 — Model-Tokenizer 128-Token Piece Cutting, Parent Passage & ACL Inheritance
- **Files:** `autorag/engine/doc_ingest.py` (`chunk_text` / `chunk_by_tokenizer`), `autorag/engine/doc_index.py` (`DocIndex.add`, `DocIndex.search`, `DocIndex.grouped_search`).
- **Scope:**
  - Cut pieces using the **model tokenizer** (`tokenizers.Tokenizer`) with the `128`-token limit (`chunk_max_tokens <= 128` enforced by schema/config), preserving a parent passage record (`parent_id`, `parent_text`, offsets) for each piece.
  - Return search results **grouped by parent** so multiple matching pieces from one parent passage do not crowd out other passages.
  - Copy source item ACL fields (`allowed_roles`, `deny_roles`, `admin_only`) onto every piece and parent, enforced pre-ranking in `DocIndex.search` / `grouped_search`.
- **Tests first:** `autorag/tests/test_g6_docs.py`:
  - `test_pieces_cut_by_model_tokenizer_respect_128_token_limit`
  - `test_each_piece_links_parent_passage_and_results_group_by_parent`
  - `test_each_piece_inherits_source_item_acl_and_prefilter_blocks_unauthorized`
- **Exit criterion:** Zero pieces exceed 128 model tokens, grouped search returns parent-grouped hits, and unauthorized principals receive zero hits/leaks.

### Step 5 — Over-Limit Question Refusal (`MSG-DOC-13`)
- **Files:** `autorag/engine/doc_index.py` (query path), `autorag/engine/embedding_adapter.py` (token-length check helper).
- **Scope:** Before embedding or searching a user question, count tokens with the model tokenizer; if `len(tokens) > max_query_tokens` (128), refuse with `DocRefusal("MSG-DOC-13", ...)` using `strings.en.yaml` (no silent truncation, no hard-coded message).
- **Tests first:** `autorag/tests/test_g6_docs.py`:
  - `test_question_exceeding_128_tokens_refuses_with_msg_doc_13`
- **Exit criterion:** Questions `> 128` model tokens fail closed with `MSG-DOC-13` formatted from `strings.en.yaml`.

### Step 6 — Re-Read / Re-Embed on Passage-Size Settings Change
- **Files:** `autorag/engine/doc_index.py` (new `index_meta` / `chunk_config_fingerprint` column/table), `autorag/engine/doc_ingest.py`.
- **Scope:** Persist a deterministic fingerprint of passage-size settings (`chunk_max_tokens`, `chunk_overlap_tokens`, `parent_max_tokens`, `tokenizer_sha256`, `model_sha256`) in SQLite `index_meta` alongside `doc_chunks`. On index open/refresh, compare active settings fingerprint against stored `index_meta`; on mismatch, mark stored document chunks stale and trigger full re-read + re-embed (atomic replace inside transaction).
- **Tests first:** `autorag/tests/test_g6_docs.py`:
  - `test_passage_size_setting_change_detected_and_triggers_reembed`
  - `test_unchanged_passage_size_skips_reembed`
- **Exit criterion:** Changing `chunk_max_tokens` or `chunk_overlap_tokens` is detected via stored `index_meta` and re-chunks/re-embeds documents; unchanged settings do not re-embed.

### Step 7 — Per-Format & Embedding Measurements (Evidence Only)
- **Files:** `autorag/proofs/g6_sb1_measurements.py` (or test-harness evidence writer), `PROJECT_HQ/WORK_ORDERS/G6-DEP-EVIDENCE/sb1_measurements.json`.
- **Scope:** Measure wall-clock time (ms), peak RSS/tracemalloc memory (MB), and output piece/vector sizes per format (DOCX, PDF, XLSX across the 9 samples) and for ONNX embedding; record raw observed numbers as evidence (no invented pass/fail targets).
- **Tests first:** `autorag/tests/test_g6_supporting_evidence.py`:
  - `test_sb1_measurements_record_time_memory_size_per_format_and_embed`
- **Exit criterion:** `sb1_measurements.json` generated offline with non-null time, memory, and size metrics for DOCX, PDF, XLSX, and ONNX embedding.

---

## Phase B — Post-G5-Merge Deliverable (Waits for G5 `item_gate` Merge)

### Step 8 — Wire `item_gate` (`gate_in`) into Document Ingestion
- **Files:** `autorag/engine/doc_ingest.py`, `autorag/engine/doc_index.py` (and G5's `item_gate` module once merged).
- **Scope:** Route every extracted document/passage through G5's `item_gate` (`gate_in`) before chunking/embedding/indexing — zero duplicate privacy/redaction logic.
- **Tests first:** `autorag/tests/test_g6_docs.py` (or `test_g6_gate_integration.py`, added/activated post-merge):
  - `test_documents_route_through_g5_item_gate_no_duplicate_logic`
  - `test_gated_pii_excluded_before_chunk_and_embedding_storage`
- **Exit criterion:** All 3 formats pass through `item_gate.gate_in`, sensitive spans are gated before storage/embedding, and zero duplicate privacy rules exist in `doc_ingest.py`.

---

## Risks
1. **G5 merge timing:** Delaying `item_gate` merge blocks Step 8; Phase A keeps the seam clean so Steps 1–7 land without duplicating privacy code.
2. **Kit restamp coordination:** Editing `strings.en.yaml` / `config.schema.yaml` requires backup + `MANIFEST.sha256` restamp (`check_kit.py`), which touches shared kit files.
3. **Tokenizer vs whitespace chunking mismatch:** Switching `chunk_text` from whitespace words to `tokenizers.Tokenizer` may affect existing `test_g6_docs.py` offsets/counts; existing tests must be checked during implementation.
4. **Pad-token regression in `embedding_adapter.py`:** `enable_padding(pad_id=0, pad_token="")` must match the exact `tokenizer_config.json` pad token (`<pad>` / `pad_id=1` or model-specific ID) for `paraphrase-multilingual-MiniLM-L12-v2-onnx-Q` to avoid silent cosine-similarity drift.

## Open Questions for PM
1. **9 sample files location:** Are the 9 DOCX/PDF/XLSX sample files provided from an external folder to copy into `autorag/tests/fixtures/g6/`, or should Step 2 generate deterministic synthetic samples in `fixtures/g6/`?
2. **Parent passage size:** What default `parent_max_tokens` (e.g., `384` or `512`) and `chunk_overlap_tokens` (e.g., `16` or `24`) should be locked in `config.schema.yaml` for the 128-token piece cutter?
3. **Pad token ID for `paraphrase-multilingual-MiniLM-L12-v2-onnx-Q`:** Should `OnnxEmbeddingAdapter` read `pad_token` / `pad_id` dynamically from `tokenizer_config.json` (with manifest hash) or pin them as OWN-10 config settings?
