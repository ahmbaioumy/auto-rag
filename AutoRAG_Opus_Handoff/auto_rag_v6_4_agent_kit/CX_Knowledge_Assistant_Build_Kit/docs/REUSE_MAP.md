# Reuse Map and Pinned Technology Choices (2026-12-14)

**Rule:** Every work order starts from this `REUSE_MAP`. New product code is written **only** as thin integration/glue around these pinned choices or for the **6 "must be written" components** listed in Section 2.

---

## 1. Reuse Map Table

| Component | Pinned choice + version + licence + offline/no-admin | Reuse type | Risk / gap |
|---|---|---|---|
| SQL Server RO driver | `SQLAlchemy 2.1.10` (MIT, offline Y, no-admin Y) + **`pymssql 2.4.8` default** (LGPL-2.1, offline Y, no-admin Y); `pyodbc 5.5.0` (MIT-0, offline Y, no-admin **N**) only if IT pre-installed MS ODBC 17/18 (D-REUSE-01) | Library | `pyodbc` needs MS ODBC Driver (admin MSI + EULA); `pymssql` bundles FreeTDS (no-admin) and is LGPL-2.1 (D22: keep unmodified and replaceable). |
| SQL safety guard (1-SELECT AST) | `sqlglot 30.40.0` (MIT, offline Y, no-admin Y); study WrenAI `6e8ac818` `engine.py:921-1050` (Apache-2.0) | Library + study | Must parse expanded CTEs/views; reject multi-statement, DML, DDL, `xp_cmdshell`; never rely on caller `read_only` flag. |
| Schema discovery & profiling | `SQLAlchemy 2.1.10` `inspect()` (MIT) + `datasketch 2.0.0` (MIT) + `rapidfuzz 3.14.7` (MIT) (all offline Y, no-admin Y); study NVIDIA Auto-Ontology (Apache-2.0) | Library + copy pattern | No permissive OSS auto-detects grain, additivity, or semi-additive stock vs flow; avoid `Desbordante` (AGPL-3). |
| Semantic layer / metrics | `dbt-semantic-interfaces 0.10.5` (Apache-2.0, offline Y, no-admin Y) + `pydantic` (MIT); study WrenAI MDL & Apache Ossie `0.1.1` | Library + study | Ossie is pre-1.0 incubating; MetricFlow (`>=0.209` Apache-2.0) requires dbt project/adapter (too heavy for desktop POC). |
| Text-to-SQL / query planner | `sqlglot 30.40.0` (MIT, offline Y, no-admin Y); study WrenAI `6e8ac818` + Auto-Ontology tool loop | Library + study | Deterministic typed-query compilation and grain/fanout guards must be written; free-SQL fallback off (D19). |
| Doc parsing & OCR (AR+EN) | `docling 2.156.0` (MIT, offline Y*, no-admin Y) + `markitdown 0.1.10` (MIT, offline Y, no-admin Y); OCR: `rapidocr-onnxruntime 1.4.4` or `easyocr 1.7.2` (both Apache-2.0, offline Y*, no-admin Y) | Library | *Weights/OCR models auto-download on 1st run unless pre-staged (D-REUSE-02); Arabic table/RTL OCR weak (KITAB-Bench <=65%). |
| Chunking | `docling-core 2.51.1` `HybridChunker` (MIT, offline Y, no-admin Y); study RAGFlow `c33cf3d7` templates | Library + study | Must preserve exact page/cell/char spans and ACL metadata per chunk; contextual prefix needs local LLM budget. |
| Embeddings (local, AR) | `fastembed 0.9.1` (Apache-2.0, offline Y*, no-admin Y) + `BAAI/bge-m3` (MIT, offline Y*, no-admin Y) or `Qwen3-Embedding-0.6B` (Apache-2.0) | Library + weights | *Pre-stage ONNX/GGUF weights offline with SHA-256 + licence and `HF_HUB_OFFLINE=1` (D-REUSE-02); `fastembed` avoids PyTorch bloat. |
| Vector store | SQLite FTS5 first; `lancedb 0.42.1` (Apache-2.0, offline Y, no-admin Y) — G0 inventories Windows wheel availability/licence on target PC; ACL/delete/crash checks gate G6 entry (D-REUSE-03, D14) | Library | Uninstalled/unbenchmarked in kit; PyPI status alpha; verify wheel/licence at G0 and pre-filter ACLs, delete/tombstone, and crash recovery at G6 entry before enabling. |
| Keyword / FTS | Python stdlib `sqlite3` FTS5 (Public Domain, offline Y, no-admin Y) (D-REUSE-03) | Library (stdlib) | Default `unicode61` does not stem Arabic; needs Arabic normalisation + transactional external-content sync triggers. |
| Hybrid fusion + rerank | Own RRF (`k=60`, ~20 LOC, Cormack SIGIR'09) + optional `BAAI/bge-reranker-v2-m3` (Apache-2.0, offline Y*, no-admin Y, off by default) via ONNX/`fastembed` | Copy pattern + library | Must apply ACL *before* each list enters RRF; enable rerank only if held-out nDCG gain offsets CPU latency. |
| ACL filter before retrieval | Study RAGFlow `c33cf3d7` `SearchDatasets` (`search.go`) & Onyx `6b210cbb` permission sync; own `PolicyGate` | Study only | Product-specific; bind cache keys to `principal + acl_epoch + source_watermark` and deny immediately on revoke. |
| Local LLM runtime | `ggml-org/llama.cpp` `llama-server` (MIT, offline Y, no-admin Y) on `127.0.0.1` via `httpx`/stdlib; user-started LM Studio allowed (D-REUSE-04) | Binary / API | Bind `127.0.0.1` only, no CORS, disable tools; enforce JSON-schema/GBNF; pin GGUF weights + SHA-256 + model licence separately. |
| Answer verification & citations | Study ARES (NAACL'24) & Auto-Ontology `run_sql`/catalog check; own deterministic verifier | Study only | No OSS verifies SQL numeric truth + grain + citation span + abstention; render numbers from SQL rows by code. |
| Scheduler / refresh & drift | Per-user Windows Task Scheduler (`schtasks`, OS built-in, offline Y, no-admin Y*) + in-app `APScheduler 3.11.3` (MIT, offline Y, no-admin Y) + `Alembic` (MIT); always-on host deferred to P4 company stage (D-REUSE-05); study Onyx `6b210cbb` | Library + copy pattern | In-process APScheduler stops when app closes; *per-user Task Scheduler needs testing with integrated DB auth/sleep; avoid LlamaIndex `_handle_upserts` delete-before-transform bug. |
| Secrets storage (Windows) | `keyring 25.7.0` (MIT/PSF, offline Y, no-admin Y) using Windows Credential Manager / DPAPI (`ctypes` `CryptProtectData`) | Library | Fail closed if vault unavailable; never plaintext; verify non-interactive access if scheduled task runs logged-out. |
| UI (local web, non-tech) | `FastAPI 0.168.0` (MIT) + `Uvicorn 0.30.3` (BSD-3) + `Jinja2 3.1.6` (BSD-3) + bundled local `htmx` (BSD-2) (all offline Y, no-admin Y) (D-REUSE-05) | Library | Zero CDN/external fonts; static assets bundled locally; bind `127.0.0.1` only; plain-English screens and freshness badges. |
| Eval harness (retrieval+answer) | `pytest` (MIT) + `ranx 0.3.21` (MIT, offline Y, no-admin Y) for Recall/MRR/nDCG; optional `ragas 0.4.4` (Apache-2.0, local LLM only) | Library | `ragas` defaults to OpenAI and cannot verify SQL numbers; primary gate must be deterministic SQL parity + local qrels. |
| Offline Windows packaging | `python-build-standalone` (MPL-2.0/PSF, offline Y, no-admin Y) + offline wheelhouse (D-REUSE-05); `PyInstaller 6.22.3` (GPLv2+commercial exc.) avoided as primary | Tool | Include PSF/MPL notices; `python-build-standalone` avoids PyInstaller AV false-positives; keep ONNX/Docling/GGUF weights external to exe. |
| User/role mgmt & login | Python stdlib `hashlib.pbkdf2_hmac` (600k) + `secrets` + `sqlite3` + `itsdangerous 2.2.0` (BSD-3, offline Y, no-admin Y) | Library (stdlib) | Enforce lockout, min-len 12, fail-closed roles (`roles.fail_closed`); exclude `sql_table` users table from discovery/index. |
| Audit logging | `structlog 26.1.0` (MIT/Apache-2.0, offline Y, no-admin Y) + append-only SQLite audit table | Library | Log principal, SQL/plan hash, ACL epoch, watermark, egress blocks; strip customer text (`privacy.log_customer_text`). |
| OS connection-table monitor | `psutil 7.0.0` (BSD-3-Clause, offline Y, no-admin Y), wheel staged offline per `D-REUSE-02` (`D-REUSE-06`) | Library | Scans engine PID + managed child PIDs (TCP/UDP) at configured poll interval (`detect-and-kill`, bounded `<250 ms` burst leakage residual risk). |

---

## 2. Components With No Reuse ("Must Be Written")

1. **Join/key/grain/additivity inference engine** — No permissive OSS detects semi-/non-additive measures (stock vs flow vs ratio) or FK-less joins without AGPL (`Desbordante`). Must write SQL-pushdown profiling + `datasketch`/anti-join verification + deterministic additivity rules.
2. **Typed Semantic Query Planner & Mixed-Source Router** — Routes exact metrics/IDs to live read-only SQL (0 LLM calls) vs prose to FTS/vector vs mixed plans with authority/effective-date/grain conflict rules.
3. **Pre-retrieval `PolicyGate` & Epoch-Bound Cache** — Enforces row/folder/column ACLs *before* SQL, FTS5, LanceDB, RRF, cache, LLM, and export; immediate deny on revocation.
4. **Transactional Staged Refresh & Atomic Generation Promotion** — Separates full load, CT/snapshot incremental poll, complete-snapshot delete reconciliation, and atomic swap with rollback (keeping revoked ACLs denied).
5. **Deterministic Answer Verifier & Number-Leak Guard** — Enforces numbers-from-SQL-rows, citation-span support, assumption labelling, and fail-closed stale/unknown abstention.
6. **Runtime Network Egress Guard** — Socket-level allow-list (`127.0.0.1` + approved SQL host only) blocking silent telemetry/CDN/HF downloads (Owner Principle P1).

---

## 3. Licence & Offline Risks (Traps to Avoid)

- **Driver dilemma (`pyodbc` vs `pymssql`):** `pyodbc` (MIT-0) requires Microsoft ODBC Driver (admin install + MS EULA redistribution check); `pymssql` (LGPL-2.1) is no-admin via bundled FreeTDS but must remain unmodified and dynamically replaceable (D22).
- **Hidden model/weight licences & silent downloads:** `Docling`, `fastembed`, `RapidOCR`/`EasyOCR`, and `llama.cpp` are permissive code, **but weights carry separate licences** (avoid CC-BY-SA weights such as SQLCoder; verify BGE-M3/Qwen3/OCR weights) and default to HuggingFace/CDN downloads unless `HF_HUB_OFFLINE=1` + local artifact paths are enforced.
- **Copyleft / source-available traps:** Avoid `Desbordante` (AGPL-3), `QueryWeaver` (AGPL-3), `DataLine`/`mlx-embeddings` (GPL-3), `Soda Core`/`MindsDB` (ELv2), `OpenMetadata ingestion` (Collate), `Chat2DB`/`Dify`/`Open WebUI` (modified/branding clauses), and `MetricFlow <0.209` (AGPL/BSL).
- **Bundling & offline leaks:** `PyInstaller` (GPLv2 with commercial exception) is legal for internal commercial use, but `python-build-standalone` + wheelhouse avoids AV false-positives; `ragas` and UI libraries must be audited for OpenAI/CDN/telemetry calls under a 30-min network-blocked G0 test.

---

## 4. Binding PM Reuse Decisions (D-REUSE-01..05, 2026-12-14)

- **D-REUSE-01 (SQL driver):** `pymssql` is the default read-only SQL Server driver (no admin required). `pyodbc` is used only if IT has pre-installed Microsoft ODBC Driver 17/18 on the target host.
- **D-REUSE-02 (Offline weights & zero egress):** All weights and models (`fastembed` + `bge-m3`, `docling`/`rapidocr`, GGUF) must be staged once with SHA-256 + licence verification; runtime must enforce `HF_HUB_OFFLINE=1` and pass a zero-egress test.
- **D-REUSE-03 (Search & vector store):** Ship SQLite FTS5 first; G0 only inventories `lancedb 0.42.1` Windows wheel availability and licence on the target PC (`docs/V6_2_GATES_G0_G10.md:25`), while pre-filter ACL, delete/tombstone, and crash-recovery checks move to the **G6 entry gate** (FTS5 used until then).
- **D-REUSE-04 (Local LLM runtime):** `llama.cpp` `llama-server` on `127.0.0.1` (user-started LM Studio allowed as an OpenAI-compatible loopback alternative), with JSON-schema/GBNF constrained decoding.
- **D-REUSE-05 (Packaging, UI & refresh host):** `python-build-standalone` + FastAPI/Jinja2/local `htmx` loopback UI (`127.0.0.1`). Scheduled refresh uses per-user Windows Task Scheduler + in-app `APScheduler`; an always-on host is deferred to the P4 company stage.
- **D-REUSE-06 (OS connection-table monitor, 2026-12-14):** `psutil 7.0.0` (BSD-3-Clause, wheel staged offline per `D-REUSE-02`) for standard-user OS connection-table scanning of the engine PID and managed child PIDs (detect-and-kill watchdog).
