# ADR-002: Stack additions for the v5 auto-RAG design

Date: 11 Dec 2026. Status: **accepted by the lead architect under D10 (kit v5.5)**. Adds to ADR-001; does not replace it. Where it differs from `ADR-003-reuse-and-licences.md`, ADR-003 wins (D14).

## Context

The v5 design (`docs/AUTO_RAG_ARCHITECTURE_v5.md`) builds the knowledge layer automatically from any database. It must:

- serve more than one SQL dialect;
- swap local model runtimes;
- compile typed queries to safe SQL.

ADR-001 assumed SQL Server only, through pymssql/pyodbc, and a single llama.cpp runtime.

## Decisions

| Need | Choice | Why | Rejected |
| --- | --- | --- | --- |
| Database access, any dialect | **SQLAlchemy Core** (reflection + read-only connections), with pymssql/pyodbc as the SQL Server drivers | One reflection API for catalog, keys and views across SQL Server, PostgreSQL, Oracle, MySQL and SQLite; the "any industry" promise includes "any database" | Hand-written per-dialect catalog queries |
| SQL rendering and safety | **SQLGlot**: render the planner's query to the source dialect; parse every statement to an AST and allow only a single SELECT over known objects | Dialect-correct output; AST checks are stronger than text filters. The audit found a doubled `NULLIF` when transpiling: render from our own AST, never transpile model text | Regex checks; raw transpiling of model SQL |
| Model runtimes | **Provider adapter**: OpenAI-compatible HTTP to a local llama.cpp server, LM Studio or Ollama, on 127.0.0.1 or an allow-listed LAN host. Capability probes at connect time (context length, JSON-schema output, Arabic, speed) choose the strategy ladder | The owner wants to swap models freely; runtimes differ in structured-output support | Binding to one runtime's Python API |
| Structured model output | JSON-schema / grammar-constrained decoding where the runtime supports it; otherwise prompted JSON with one repair round, then refusal | Typed queries must parse every time | Free-text parsing |
| Keyword search | SQLite FTS5 (bundled). *Confirmed by ADR-003 (D14).* | Local, no service, handles AR data after normalization | External search servers |
| Vector search | **Superseded by ADR-003: LanceDB (pinned), decided (D14).** Original: start with an in-process index in the local store; LanceDB only if measured recall or speed needs it | Fewer moving parts; decide by measurement (audit finding). The measurement now checks the choice at G2 but does not reopen it unless LanceDB fails | A vector database service |
| Embeddings and reranker | Local multilingual models (BGE-M3 class embeddings; multilingual cross-encoder reranker), bundled files. Model names pinned in ADR-003 | English documents and Arabic text inside data; offline | Cloud embeddings |
| Data checks during build | Python + SQL pushed to the source (counts, distinct, inclusion checks) with sample limits from config | Profiling at source scale without copying data | Copying tables locally |

## Reference designs to study (not dependencies)

Use these to learn patterns. Each one must pass a licence check and an offline check before it is allowed in as a dependency.

- Wren AI MDL (Apache-2.0)
- MetricFlow (Apache-2.0 from v0.209.0)
- Vanna (MIT)
- Boring Semantic Layer

## Consequences

- The SQL Server connector becomes one SQLAlchemy dialect configuration, not custom code.
- Spike databases in SQLite and SQL Server run through the same code path.
- Model swaps are a config change plus an automatic capability probe.
