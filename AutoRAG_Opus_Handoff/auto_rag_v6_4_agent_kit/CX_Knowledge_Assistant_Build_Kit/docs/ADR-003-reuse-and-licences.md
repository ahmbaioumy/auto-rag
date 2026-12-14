# ADR-003: Reuse plan and licence rules

## v6 review overlay

This is the historical v5.5 acceptance record and is **not** blanket code, license, offline, or packaging approval for v6. Use `V6_RESEARCH_REGISTER.md` for the updated candidate evidence and `V6_ARCHITECTURE_AND_RESEARCH.md` for the v6 reuse boundary. No upstream code/model was copied. Exact version, package/subdirectory license, transitive terms, model artifact license, release/hash and offline behavior must be rechecked before bundling anything. The approved v6 deployment scope is not the prior service stack; see ADR-004.

---

Date: 11 Dec 2026. Status: **accepted by the lead architect under D10 (kit v5.5, D14)**. It wins over ADR-001 and ADR-002 where they differ.
Source: `docs/research/OPEN_SOURCE_LANDSCAPE.md` (delegated research, 11 Dec 2026). That file holds the evidence tags; re-check each licence when its version is pinned.

## Rule

- A dependency may be bundled only if all of these hold:
  - its licence is permissive (MIT, BSD, Apache-2.0, MIT-0, ISC, PSF);
  - it works with networking disabled;
  - it is pinned to an exact version with its licence recorded in `THIRD_PARTY_LICENSES.md` (to be created with the first code).
- LGPL is allowed only as an unmodified, replaceable Python package, after the owner approves it. **pymssql is approved under D10 (D22)** as a non-default driver; the default stays pyodbc. GPL and AGPL are not allowed.
- "Source-available", Elastic, BSL or commercial-only terms are not allowed.

## Adopt (as dependencies)

| Need | Choice | Licence (per research) | Notes |
| --- | --- | --- | --- |
| Database reflection, connections | SQLAlchemy Core | MIT | Any dialect |
| SQL Server driver | **pyodbc** (default), pymssql (allowed) | MIT-0 / LGPL | pyodbc needs the Microsoft ODBC driver installed. Its redistribution terms need a legal check before bundling. pymssql bundles FreeTDS (no admin install) but is LGPL (approved under D10, D22, as an unmodified replaceable package). Both stay available in config (`sources.sql_driver`). |
| SQL parse, render, safety | SQLGlot | MIT | Render from our own AST; never transpile model text |
| Semantic model types | dbt-semantic-interfaces | Apache-2.0 | Typed schema for metrics and measures (`non_additive_dimension`, `window_choice`). Our model extends it with grain, proof and provenance. |
| Optional metric renderer | MetricFlow **≥ 0.209 only** | Apache-2.0 from 0.209 (earlier: AGPL/BSL) | Only if it renders T-SQL correctly in tests |
| Join candidate sketches | datasketch (MinHash / LSH) | MIT | Candidates only; exact verification in SQL |
| Document parsing | Docling or MarkItDown | MIT | Docling models, and any OCR model used when `documents.ocr_enabled` is on, must be pre-bundled for offline use and added to this table when pinned (open item S3-2) |
| Vector store | LanceDB (pinned) | Apache-2.0 | sqlite-vec is pre-v1 (breaking changes) |
| Keyword search | SQLite FTS5 | Public domain | Bundled with SQLite |
| Embeddings / reranker | bge-m3 or Qwen3-Embedding-0.6B; bge-reranker-v2-m3 | Check each model card at pinning | Bundled files |
| Model runtime | llama.cpp server (`json_schema` / GBNF) | MIT | Ollama and LM Studio through the OpenAI-compatible API; MLX only after testing |
| Validation models | Pydantic | MIT | Typed contracts between stages |

## Study (design patterns, no dependency)

- **NVIDIA Auto Ontology** (Apache-2.0), the closest to our goal at about 50–60%. Study its catalog ingest, profiling sample rules, query-history metric mining, tool loop (`retrieve` / `run_sql` / `submit` with names validated against the catalog), Ossie converter and evaluation method. It needs Docker and Postgres and has no SQL Server connector, so we do not embed it.
- **WrenAI MDL** (Apache core; AGPL modules may come): the semantic-layer file design.
- **Boring Semantic Layer** (MIT), its LLM semantic-model generator, and dlt schema contracts.
- **ontology-layer** (MIT): review-queue UI ideas.
- **Arctic-Text2SQL-R1**, **OmniSQL** and **XiYan-SQL** (model candidates for the bake-off; check each model card's licence).

## Avoid

| Project | Reason |
| --- | --- |
| Desbordante | AGPL-3.0 (best inclusion-dependency library; we implement the needed checks ourselves) |
| DataLine, QueryWeaver, SQLBot | GPL / AGPL / modified GPL |
| Chat2DB 5.3+ | Modified Apache: embedding or OEM needs a commercial licence |
| Soda Core v4 | Elastic License 2.0 |
| OpenMetadata ingestion package | Collate Community License |
| MindsDB | Conflicting licence signals |
| mlx-embeddings | GPL-3 |
| ydata-sdk, deepchecks | Proprietary / AGPL |
| SQLCoder weights | CC-BY-SA-4.0 (share-alike) |
| Vanna | Archived March 2026 (study only) |

## Interchange

Export and import **Apache Ossie** YAML (incubating; formerly Open Semantic Interchange). Our richer fields go in its extension area. Ossie is an exchange format, not our internal model.
