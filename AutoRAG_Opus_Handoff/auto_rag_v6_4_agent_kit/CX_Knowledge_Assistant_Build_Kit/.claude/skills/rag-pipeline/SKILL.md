---
name: rag-pipeline
description: Use for the retrieval layer (knowledge cards, value index, verified examples, document chunks), document parsing, Arabic text handling, embeddings, reranking, question routing, citations and faithfulness checks.
---

# RAG pipeline

- Parse PDF, Word, Excel, text; keep source file, page or sheet, and modified time with every chunk.
- Arabic normalisation (alef forms, ya/alef maqsura, ta marbuta, diacritics, tatweel) of data values and Arabic text inside data, before indexing and at query time. Questions are English only in v1; Arabic questions are deferred (D5).
- Structure-aware chunking (headings → sections → paragraphs), with the heading path kept on each chunk; sizes from `retrieval.chunk_*`.
- Embeddings: local multilingual (BGE-M3 class). Stores (ADR-003, D14): **vectors in LanceDB (pinned), keywords in SQLite FTS5**; index per knowledge version. This supersedes the older "in-process index first" line of ADR-002.
- One retrieval layer serves knowledge cards, the value index, verified examples and document chunks: hybrid (SQLite FTS5 keyword + LanceDB vector), RRF fusion, optional local reranker. The role filter is applied **before** ranking.
- Router: fixed plan templates per intent (no free agent loops). Data questions go through a typed query and the planner; document questions go through retrieval and cited generation. Log the plan for "How I got this".
- Faithfulness: each cited sentence is checked against its chunk; unsupported sentences are removed or flagged.
- Rule extraction: policy text (thresholds, targets, exclusions) becomes candidate business rules that corroborate or conflict with data items.
- Numbers in answers come only from SQL or parsed tables, never from retrieved prose unless cited as such.
- v6/Q13/Q26b: apply ACL scope before candidate generation/ranking and again before model/cache/export. Never reuse a stale answer for “latest”; use live authorized source results or validated watermarks and display evidence time. Strict offline is default; website import is explicit admin one-shot only.
