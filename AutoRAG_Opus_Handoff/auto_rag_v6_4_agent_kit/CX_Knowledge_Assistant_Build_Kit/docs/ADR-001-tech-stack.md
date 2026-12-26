# ADR-001: Technology stack

## v6 review overlay

The accepted stack below is retained as a v5 POC decision/history. For the proposed current POC, Q26a/Q26b and ADR-004 define a local connector, standard-user loopback browser, independent local knowledge layer, user-supplied local model adapters, live current source reads and strict offline default. Do not infer that the older service/LAN/runtime is still selected or implemented. Any move to central LAN requires a separate approved ADR.

---

**Status:** Accepted for POC, reviewed in v3.0 (`docs/REVIEW-v3.md`). Change only through the work protocol.
**Date:** 2026-12-11
**Kit v5.5:** where this file and `ADR-003-reuse-and-licences.md` or `ADR-002-auto-rag-stack.md` differ, **ADR-003 wins**, then ADR-002 (architect decision D14 under D10). Rows that differ are marked "superseded by ADR-003" below. Precedence of all governing documents: see `OWNER_DECISIONS.md`.

## Decision

| Layer | Choice | Why |
| --- | --- | --- |
| Engine language | Python 3.12 | Strong data, SQL and local-LLM libraries; the product owner reads Python |
| Engine service | FastAPI + Uvicorn, listening on the local network only | Simple, typed, async; one process serves the desktop apps |
| Model runtime | llama.cpp server (`llama-server`) bundled as a binary, GGUF model files | Runs on Apple silicon (Metal) and Windows (CPU or GPU); OpenAI-compatible local endpoint; no telemetry; no model downloads |
| Model slot | Any OpenAI-compatible endpoint on an allow-listed local address | Lets LM Studio, Ollama or an in-house model on the company network plug in by config |
| Model choice | Decided by the G2 bake-off on golden questions. Candidates: current Qwen instruct models around 14B and around 30B, plus one alternative of similar size | Qwen family is strong in Arabic and SQL; final pick is measured, not assumed |
| Embeddings | BGE-M3 (multilingual, Arabic + English), run locally | Good retrieval for English documents and for Arabic text inside data; offline. Arabic *questions* are deferred (D5) |
| Knowledge store | SQLite (app state, knowledge layer, glossary, rules, versions, chats) with **FTS5 for keyword search** + **LanceDB, pinned, for vectors**, in a versioned folder per knowledge version (confirmed by ADR-003, D14) | Files only, no server; a whole version can be copied, gated and rolled back |
| Source DB driver | **Superseded by ADR-003 (pyodbc default via SQLAlchemy Core, pymssql allowed; `sources.sql_driver`).** Original: `pymssql` (bundles FreeTDS, no system driver install); `pyodbc` optional by config | No admin rights needed on the engine machine (pymssql); pyodbc needs the Microsoft ODBC driver |
| Documents | **Superseded by ADR-003 (Docling or MarkItDown; models pre-bundled for offline use).** Original: `pypdf`/`pdfplumber`, `python-docx`, `openpyxl`, plain text | Common formats, offline |
| Arabic text | Normalisation (alef/ya/ta marbuta variants, diacritics, tatweel) of **data values and Arabic text inside data** before indexing and search | Better Arabic matching of data; Arabic questions are deferred (D5) |
| Web Reader | Playwright with a bundled Chromium (built after gate G4, D17) | Real browser for JavaScript pages, login recording and downloads; bundled so nothing downloads at run time |
| Scheduler | APScheduler inside the engine | Nightly refresh, retries, backups |
| Desktop app | PySide6 (Qt), one code base for macOS and Windows | Native desktop, no browser; product owner already used PySide6 |
| Charts and export | Qt Charts (included in PySide6) in the app; `openpyxl` for Excel export | Offline, no extra dependency |
| Packaging | PyInstaller (one-folder) for the desktop app on the shared folder; installer for the engine machine bundling Python runtime, llama.cpp, model files, Chromium | No internet at install or run time |
| Config | YAML files validated by a JSON Schema (`config/config.schema.yaml`); edited through admin screens | Config-first rule |
| Secrets | Encrypted at rest with a machine-bound key (OS keychain on macOS, DPAPI on Windows) | No plain-text passwords |
| Tests | pytest; golden tests driven by `poc/golden/golden_questions.csv` | Same tests every build |

## Local-only enforcement (non-negotiable)

- Engine and desktop app install a **network guard** at start-up: every outbound socket is checked against `network.allowed_hosts` / `network.allowed_cidrs`. Anything else is refused and logged.
- Set and verify: `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, Playwright browsers path pointing to the bundled folder, no update checks in any library.
- CI test: run the full test suite with networking disabled.

## Consequences

- Moving the engine from the Mac mini to a Windows server is a reinstall plus config, no code change.
- Model swaps are config changes; the benchmark re-runs after each swap.
- Anything that needs the internet is out of scope by design.

## v3.0 review notes

The stack was challenged component by component; no technology is replaced (no evidence that an alternative is better for this POC). Changes are to how it is used:

| Item | Decision |
| --- | --- |
| Engine exposure | Bind to 127.0.0.1 in the POC; LAN access only with TLS and per-user sessions (production) |
| Tool calls | Intent output uses llama.cpp JSON-schema / grammar-constrained generation; invalid output retried once, then refused |
| Concurrency | Realistic target on a Mac mini: 1-2 model requests at a time (`model.max_concurrent_requests`), the rest queued with visible position |
| Model files | Checksum recorded at import and verified at every load |
| Licences | Model bake-off (ADR-002) records each candidate's licence and confirms company use and possible resale are allowed; BGE-M3, llama.cpp, LanceDB, Playwright and PySide6 licences recorded at Gate 0 |
| Arabic | Arabic text in data is tested with T1; E5 (Arabic questions) is deferred (D5) |
| Domain logic | Pack plugins are plain Python modules loaded by manifest; no plugin may import network or database libraries |

## v3.1 review notes

| Item | Decision |
| --- | --- |
| Plugin execution | Out-of-process worker using Python `multiprocessing` (spawn), with per-call timeout and memory limit (`resource` limits on macOS/Linux, job objects on Windows); hash-pinned, approved first-party code only. In-process execution rejected. OS-level isolation for third-party packs is a production item (`PLUGIN_SECURITY_MODEL.md`) |
| Query planning | Implemented in the core as a planner over the profile's analytical model; SQL builder renders only approved plans (`SEMANTIC_QUERY_PLANNER.md`) |
| Config | `default.yaml` is production-safe; `profiles/poc_test.yaml` holds test exceptions and turns on TEST MODE |
| Purity check | Word check as a test now; the Python `ast` scan of identifiers and string literals is deferred beyond G4 (D18) |

## v3.2 review notes

| Item | Decision |
| --- | --- |
| Profile and approval integrity | Python `cryptography`: Ed25519 signatures for exports, HMAC-SHA256 for local stores; keys in the OS key store. Offline, permissive licence. **Deferred beyond G4 (D18); built with the profile export feature** |
| Plugin worker hardening (built only when a pack ships code, D18) | `python -I -S -B`, cleared environment, empty working folder, PEP 578 audit hook, resource limits. Fault isolation for first-party code only; third-party packs refused |
| Engine account | Production engine runs as a dedicated service account (per-user secret stores) |
| Config naming | App feature group renamed `conversation` (was `chat`) so core names never collide with pack channel names |
