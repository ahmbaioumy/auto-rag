# G6 Kit Step Proposal: Honest Chunk Units, Derived Vector Piece Size, and Runtime Pad ID

**Status:** Proposal only (kit files NOT edited).  
**Target:** One coordinated G6 kit step (`K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`, plus `PROJECT_HQ\WORK_ORDERS\G6-MANUAL-DRAFT.md`).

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
    help: Largest document passage returned and quoted, measured in words. Documents are split at headings and paragraphs first; for meaning search, long passages are automatically split into smaller pieces that fit the embedding model.
    admin_label: Max document passage size (words)
    description: Largest document passage returned and quoted, measured in words. Documents are split at headings and paragraphs first; for meaning search, long passages are automatically split into smaller pieces that fit the embedding model.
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
    description: Words repeated between neighbouring passages so meaning is not cut across boundaries.
    recommended: 96
    group: retrieval
    tier: Advanced
  vector_piece_max_tokens:
    type: int
    default: 0
    locked: true
    screen: Knowledge > Documents > Advanced
    help: Display-only limit computed automatically from the loaded embedding model (model max_length minus special tokens minus capped heading prefix). Never edited by hand.
    admin_label: Embedding piece size (model-derived tokens)
    description: Display-only limit computed automatically from the loaded embedding model (model max_length minus special tokens minus capped heading prefix). Never edited by hand.
    recommended: 0
    group: retrieval
    tier: Advanced
```

### Note on displaying the derived piece size
- `config.schema.yaml:7` defines `locked: true` as the schema's read-only display mechanism (`# locked: true = always on; the admin screen shows it read-only.`).
- If the G8 Settings UI can render a computed status row directly from the active `OnnxEmbeddingAdapter` (e.g., `max_length - special_tokens - capped_heading_prefix`), **no schema key is strictly needed** and `vector_piece_max_tokens` above can be omitted.
- If the Settings UI renders strictly from `config.schema.yaml` keys, include `vector_piece_max_tokens` with `locked: true` and `default: 0` (meaning *"derived at runtime from the loaded embedding model"*), and have the Settings UI display the live computed integer from the loaded model rather than `0`.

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

*(Unchanged: `512` words and `96` words remain the passage defaults per `WO-G6-DOCS-plan-v2.1.md:206`. No `vector_piece_max_tokens` key is added to `default.yaml` unless a schema entry requires it, in which case `vector_piece_max_tokens: 0` is placed beside it as a locked runtime-derived placeholder.)*

---

## 4. `config/strings.en.yaml`

*(Note: `config.schema.yaml` holds `admin_label` and `help` directly; `strings.en.yaml` holds user-facing refusal/status messages `MSG-DOC-*`. `MSG-DOC-01..12` exist; `MSG-DOC-NEW` is reserved by `WO-G6-DOCS-plan-v2.1.md` for weak-evidence refusal.)*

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
  MSG-DOC-13: "Your question is too long for meaning search ({tokens} tokens; the limit is {max_tokens}). Shorten the question or ask one question at a time."
```

*(If `MSG-DOC-13` is already assigned when `MSG-DOC-NEW` from `WO-G6-DOCS-plan-v2.1.md` is finalized, use the next free `MSG-DOC-NN` slot.)*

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
- **`retrieval.chunk_max_tokens`** (int `128..2048`, default `512`, Settings > Knowledge > Documents > Advanced): Largest document **passage** returned and quoted, counted in **words**. Splits happen at headings and paragraphs first.
- **`retrieval.chunk_overlap_tokens`** (int `0..512`, default `96`, Settings > Knowledge > Documents > Advanced): **Words** repeated between neighbouring passages so meaning is not cut. Must be smaller than the passage size (`MSG-DOC-06`).
- **Embedding piece size** (read-only display, derived from the loaded model): Maximum **piece** length (in model tokens) that the embedding model can read at once (`max_length` minus special tokens minus the capped heading prefix). Long passages are split into overlapping pieces automatically for meaning search; quotes still come from the full passage.
```

Glossary additions (replacing the single `Chunk` bullet at line 42):

```markdown
- **Passage**: A readable section of a document (up to `retrieval.chunk_max_tokens` words, split at headings and paragraphs) that the app stores, checks permissions on, and quotes in answers.
- **Piece**: A smaller slice of a passage sized automatically to fit the embedding model's token limit (for example 128 tokens) so meaning search never silently cuts off the end of a passage.
```

---

## 6. Runtime Requirement (Non-Kit Companion Note)

- **Pad token ID:** `autorag/engine/embedding_adapter.py` must read `padding.pad_id` and `padding.pad_token` from `tokenizer.json` (and `max_length` from `tokenizer_config.json`) at load time rather than hardcoding `pad_id=0, pad_token=""` (which currently pads with `<s>` id `0` instead of `<pad>` id `1`).
