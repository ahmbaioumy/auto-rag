# G6 Documents and Search - Manual & Glossary Draft (OWN-10), S1-A part

## Admin Manual Entries

### Documents (`documents.*`)

- **`documents.max_file_mb`** (int `1..1000`, default `50`): Largest document the app reads. Bigger files are refused with a message (`MSG-DOC-04`).
- **`documents.ocr_enabled`** (locked `false`): Not available in this version. Image-only or scanned files are refused with `MSG-DOC-02`; nothing is guessed from pictures.
- **`documents.extract_rules`** (locked `false`): Not available in this version. Documents are searched and quoted, never turned into business rules.
- **`documents.role_scope_from_folder`** (bool, default `true`): Each document takes the roles of the nearest listed parent folder. A folder with no listed ancestor is admin-only.
- **`documents.folder_scopes`** (`list[folder_scope]`, default `[]`): Folder and the roles allowed to see its documents.
- **`documents.authoritative_folder`** (path, default empty): Documents under this folder are marked authoritative; documents elsewhere can only confirm or flag a conflict.

### Search (`retrieval.*`)

- **`retrieval.chunk_max_tokens`** (int `32..2048`, default `128`): Largest document piece in model tokens. Cannot exceed the installed embedding model limit shown in status (`MSG-DOC-14`).
- **`retrieval.chunk_overlap_tokens`** (int `0..512`, default `16`): Tokens repeated between neighbouring pieces. Must be smaller than the piece size (`MSG-DOC-06`).
- **`retrieval.parent_max_words`** (int `100..2000`, default `350`): Largest parent passage kept for context, counted in words. Never crosses a section or sheet border.
- **`retrieval.keyword_top_k`** (int `5..500`, default `50`): Keyword results taken before merging.
- **`retrieval.vector_top_k`** (int `5..500`, default `50`): Meaning-search results taken before merging (used once embeddings are installed).
- **`retrieval.fusion_k`** (int `1..200`, default `60`): Constant used to merge keyword and meaning results (Reciprocal Rank Fusion).
- **`retrieval.embedding_model_path`** (path, default `models/embedding`, Settings > Model, Advanced): Folder containing the approved offline embedding model; no download occurs. Missing folder/files: meaning search is refused (`MSG-DOC-03`), keyword search keeps working. Web addresses and network paths are rejected (`MSG-DOC-08`).
- **`retrieval.contextual_prefix`** (locked `false`): Not available in this version. Each piece carries its title and heading path from fixed rules; no model writes extra text.
- **`retrieval.rerank_enabled`** (bool, default `false`): Stays off until G7 proves quality and speed.

### Isolated Document Workers (`doc_worker.*`)

- **`doc_worker.active_process_limit`** (locked `1`, Settings > Documents > Isolation, Advanced): Security limit — maximum number of processes allowed inside each zero-capability AppContainer worker Job Object. Locked at `1` to block child-process spawning.
- **`doc_worker.wait_poll_sec`** (float `0.01..5.0`, default `0.05`, Settings > Documents > Isolation, Advanced): Poll interval while waiting for pipe output from an isolated worker.
- **`doc_worker.teardown_wait_sec`** (float `1.0..60.0`, default `5.0`, Settings > Documents > Isolation, Advanced): Maximum wait for worker exit during teardown before revoking ACL grants and deleting the profile.
- **`doc_worker.pipe_buffer_bytes`** (int `4096..1048576`, default `65536`, Settings > Documents > Isolation, Advanced): Buffer size for the anonymous parent-worker communication pipes.
- **`doc_worker.icacls_timeout_sec`** (float `5.0..300.0`, default `60.0`, Settings > Documents > Isolation, Advanced): Timeout for each `icacls` grant/revoke call during setup and teardown.
- If the isolated worker cannot start safely, the app refuses with **`MSG-DOC-12`** and never falls back to an unconfined process.

### Behaviour to know

- A person only ever searches documents they may see; the access check happens before ranking, so restricted pieces and their counts never appear.
- Customer contact data (emails, phones, cards, IDs) is masked before a piece is stored, when `privacy.mask_customer_data` is on.
- If the database engine lacks full-text search, search is refused with `MSG-DOC-07` rather than guessing.

## Glossary

- **Chunk**: A piece of a document (heading-aware) with exact start/end positions in the original text.
- **Structural prefix**: Document title plus heading path, added by fixed rules for search only; never quoted as source text.
- **Prefilter**: Removing pieces a user may not see before any ranking happens.
- **RRF (Reciprocal Rank Fusion)**: Merges keyword and meaning rankings by summing 1/(k+rank) for each list.
- **FTS5**: The database's built-in full-text keyword search.
- **OCR**: Reading text from images; off and unavailable in this version.
