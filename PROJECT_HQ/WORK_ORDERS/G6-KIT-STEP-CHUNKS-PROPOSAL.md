# G6 Kit Step Proposal: Honest Chunk Units, Derived Vector Piece Size, and Runtime Pad ID (v2)

**Status:** Proposal only (kit files NOT edited).  
**Target:** One coordinated G6 kit step (`K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`, plus `PROJECT_HQ\WORK_ORDERS\G6-MANUAL-DRAFT.md`) and S-B1 runtime follow-ups.

---

## 1. Key-Rename Assessment (No Rename Required)

Keeping `retrieval.chunk_max_tokens` and `retrieval.chunk_overlap_tokens` is **safe without a key rename**:
- Every reader in the codebase already treats them as **whitespace-separated word counts** for passages:
  1. `autorag/engine/doc_ingest.py:234` — `max_tokens=int(config.get("retrieval.chunk_max_tokens"))`
  2. `autorag/engine/doc_ingest.py:235` — `overlap_tokens=int(config.get("retrieval.chunk_overlap_tokens"))`
  3. `autorag/tests/test_g6_docs.py:301` — `retrieval={"chunk_max_tokens": 128, "chunk_overlap_tokens": 0}`
- Updating `admin_label`, `help`, and `description` to state **"words"** fixes the misleading unit for admins without breaking config compatibility or existing tests.

---

## 2. `config/config.schema.yaml`

*(No new schema key is added; the key count in `config.schema.yaml` does not change.)*

### Current text verbatim (`config/config.schema.yaml:2668-2693`)

```yaml
  chunk_max_tokens:
    type: int
    default: 512
    range:
    - 128
    - 2048
    screen: Knowledge > Documents > Advanced
    help: Largest document piece. Documents are split at headings and paragraphs first.
    admin_label: Max document chunk size (tokens)
    description: Largest document piece. Documents are split at headings and paragraphs first.
    recommended: 512
    group: retrieval
    tier: Advanced
  chunk_overlap_tokens:
    type: int
    default: 96
    range:
    - 0
    - 512
    screen: Knowledge > Documents > Advanced
    help: Text repeated between neighbouring pieces so meaning is not cut.
    admin_label: Document chunk overlap (tokens)
    description: Text repeated between neighbouring pieces so meaning is not cut.
    recommended: 96
    group: retrieval
    tier: Advanced
```

### Exact new text (`config/config.schema.yaml`)

```yaml
  chunk_max_tokens:
    type: int
    default: 512
    range:
    - 128
    - 2048
    screen: Knowledge > Documents > Advanced
    help: The longest document passage, in words, that is shown to the AI and quoted. Documents are split at headings and paragraphs first. For searching, long passages are split into smaller pieces automatically.
    admin_label: Max document passage size (words)
    description: Longest document passage (in words) shown to the AI and quoted.
    recommended: 512
    group: retrieval
    tier: Advanced
  chunk_overlap_tokens:
    type: int
    default: 96
    range:
    - 0
    - 512
    screen: Knowledge > Documents > Advanced
    help: Words repeated between neighbouring passages so meaning is not cut across boundaries.
    admin_label: Document passage overlap (words)
    description: Words repeated between neighbouring passages.
    recommended: 96
    group: retrieval
    tier: Advanced
```

### G8 Settings UI Requirement (Computed Status Row — No Schema Key)
- On `Knowledge > Documents > Advanced`, display a **computed status row** (no schema key, not persisted in `default.yaml`) showing the live model-derived piece limit:
  - **`Search piece size: N tokens, set automatically by the search model`**
  - Where `N` is computed at runtime from the active model (`max_length` minus special tokens minus capped heading prefix).

---

## 3. `config/default.yaml`

### Current text verbatim (`config/default.yaml:304-305`)

```yaml
  chunk_max_tokens: 512
  chunk_overlap_tokens: 96
```

### Exact new text (`config/default.yaml`)

```yaml
  chunk_max_tokens: 512
  chunk_overlap_tokens: 96
```

*(Unchanged: `512` words and `96` words remain the passage defaults per `WO-G6-DOCS-plan-v2.1.md:206`.)*

---

## 4. `config/strings.en.yaml`

*(Today's `MSG-DOC-01..12` are in `strings.en.yaml:508-519`, so today's next free ID is **`MSG-DOC-13`** — or the next free `MSG-DOC` ID at the time of the kit step if `MSG-DOC-NEW` for weak-evidence refusal is assigned first.)*

### Current text verbatim (`config/strings.en.yaml:513, 518`)

```yaml
  MSG-DOC-06: "The document chunk settings are not valid: the overlap must be smaller than the chunk size. Fix 'Document chunk overlap' in Settings."
```
```yaml
  MSG-DOC-11: "This document piece is not available to you."
```

### Exact new text (`config/strings.en.yaml`)

```yaml
  MSG-DOC-06: "The document passage settings are not valid: the overlap must be smaller than the passage size. Fix 'Document passage overlap (words)' in Settings."
```
```yaml
  MSG-DOC-11: "This document passage is not available to you."
```
```yaml
  MSG-DOC-<next free>: "Your question is too long to search the documents (about {words} words; the limit is about {max_words}). Please shorten it, or ask one question at a time."
```

*(Today's next free id: `MSG-DOC-13`.)*

### Behaviour & Test Requirements for `MSG-DOC-<next free>`
- `max_words` is derived from the active tokenizer's content-token limit and **rounded down** (`floor`).
- Appears **ONLY** when document search is needed; **pure data questions are not affected**.
- **Required tests (2):**
  1. Document-search question exceeding the model's token limit refuses with `MSG-DOC-<next free>` (`words` / `max_words` populated).
  2. Pure data question of the same length proceeds normally without triggering `MSG-DOC-<next free>`.

---

## 5. Manual & Glossary (`PROJECT_HQ/WORK_ORDERS/G6-MANUAL-DRAFT.md`)

*(The kit `docs/` folder has no entries for `chunk_max_tokens` or `chunk_overlap_tokens`; they live in `G6-MANUAL-DRAFT.md`.)*

### Current text verbatim (`PROJECT_HQ/WORK_ORDERS/G6-MANUAL-DRAFT.md:17-18, 42`)

```markdown
- **`retrieval.chunk_max_tokens`** (int `128..2048`, default `512`): Largest document piece, counted in words. Splits happen at headings and paragraphs first.
- **`retrieval.chunk_overlap_tokens`** (int `0..512`, default `96`): Words repeated between neighbouring pieces. Must be smaller than the piece size (`MSG-DOC-06`).
```
```markdown
- **Chunk**: A piece of a document (heading-aware) with exact start/end positions in the original text.
```

### Exact new text (`PROJECT_HQ/WORK_ORDERS/G6-MANUAL-DRAFT.md`)

```markdown
- **`retrieval.chunk_max_tokens`** (int `128..2048`, default `512`, Settings > Knowledge > Documents > Advanced): The longest document **passage**, in **words**, that is shown to the AI and quoted. Splits happen at headings and paragraphs first. Changing the passage size takes effect only once the documents are read in again, and the app marks them as due for it.
- **`retrieval.chunk_overlap_tokens`** (int `0..512`, default `96`, Settings > Knowledge > Documents > Advanced): **Words** repeated between neighbouring passages so meaning is not cut. Must be smaller than the passage size (`MSG-DOC-06`). Changing the overlap takes effect only once the documents are read in again, and the app marks them as due for it.
- **Search piece size** (display-only status row, set automatically by the search model): Maximum **piece** length (in tokens) that the search model can read at once (`max_length` minus special tokens minus the capped heading prefix). Long passages are split into overlapping pieces automatically for searching; quotes still come from the full passage.
```

Glossary additions (replacing the single `Chunk` bullet at line 42):

```markdown
- **Passage**: A readable section of a document (up to `retrieval.chunk_max_tokens` words, split at headings and paragraphs) that the app stores, checks permissions on, and quotes in answers.
- **Piece**: A smaller slice of a passage sized automatically to fit the search model's token limit (for example 128 tokens) so searching never silently cuts off the end of a passage.
```

---

## 6. S-B1 Runtime Requirements (Non-Kit Companion Items)

1. **Pad token ID:** `autorag/engine/embedding_adapter.py` must read `padding.pad_id` and `padding.pad_token` from `tokenizer.json` (and `max_length` from `tokenizer_config.json`) at load time rather than hardcoding `pad_id=0, pad_token=""` (which currently pads with `<s>` id `0` instead of `<pad>` id `1`).
2. **Re-read-due mechanism on passage-size change (missing today — add to S-B1 with test):**
   - **Code check (`autorag/engine/doc_ingest.py:42-60,230-261`; `autorag/engine/doc_index.py:67-97`):** Neither `Chunk` nor `DocIndex` currently records `chunk_max_tokens` / `chunk_overlap_tokens`, and there is no mechanism to mark existing documents as due for re-ingestion when those settings change.
   - **S-B1 requirement:** Persist the active `(chunk_max_tokens, chunk_overlap_tokens)` in `DocIndex` metadata; when either setting differs from the indexed value, mark all indexed documents as due for re-read (and block mixed-size incremental additions until re-ingested).
   - **Required test:** Index a document at `chunk_max_tokens=512`, change `chunk_max_tokens` (e.g. to `256`), and verify the index reports documents are due for re-read rather than mixing old and new passage sizes.
