# WO-G6-DOCS — Document evidence and hybrid retrieval (plan v2)

Status: proposed plan; implementation requires the applicable PM stamp and separate authorization. Gate G6; Tier-F; Lean bar, 2026-12-21. Builder records exact base revision and dirty-tree state. `R\` = `autorag\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan header

- **Allowed kit sources:** `K/docs/REUSE_MAP.md`; `K/docs/V6_2_GATES_G0_G10.md:13`; `K/docs/contracts/ACCESS_CONTRACT.md`; `K/config/config.schema.yaml` documents/retrieval/evaluation/privacy sections; `K/config/strings.en.yaml`. Confirm active line mappings before implementation.
- **Project sources:** `PROJECT_HQ/07_DECISIONS_LOG.md`; `WO-G4-QA-plan-v2.md`; G5 merged refresh contract/types; `PROJECT_HQ/BACKLOG.md`; original plan and complete independent challenge in `run-G6G9-plan/attempt-1/result.json` and `run-G6G9-planchal/attempt-1/result.json`; PM revision rulings.
- No skills are authorized. No dependency use before OWN-23 scout, licence/transitive review, measured footprint, offline-vendoring review and PM approval.
- **Builder lanes:** PM records eligible builder identities and handoffs. Independently authored fixtures/oracles; no self-review; preserve A7 prohibition on Luna implementing oracle-checked code it planned or oracle-checked metric code.
- **Review/Lean bar:** two builder sessions, S-A/S-B; one independent gate audit and one result challenge; findings tagged GATE-BLOCKING or BACKLOG; one fix round, then verify-only. PM is final judge.
- **OWN-10/19:** no hard-coded operational literals; full schema metadata, ConfigService validation/persistence/runtime proof, literal scan and `G6-MANUAL-DRAFT.md` with index/glossary entries. Settings-page/save/restart presentation belongs to G8.
- Synthetic data or authorized owner-dummy data only; standard-user single_pc; local accounts; masking ON; English questions only (`MSG-SEM-05` otherwise); actual pinned ~0.5B GGUF; services bind `127.0.0.1`; zero internet runtime traffic.
- Back up approved kit edits completely to `_backup_before_G6/`; validate/restamp with `build_v64_bundle.py --check` only. Never run `build_golden.py` or `run_core_harness.py`. Preserve unrelated changes.

## Gate and coordination contract

IN: supported text-bearing DOCX/PDF/XLSX, exact spans/tables, Arabic-English source text, ACL-prefiltered lexical/vector fusion, real reranker ablation, offline corpus proof and G4 structured/document answer integration.
OUT/BACKLOG: OCR, `documents.extract_rules`, LLM contextual prefixes, multilingual questions, uploads, broad format expansion and production tuning. Image-only PDFs are explicitly refused; a required supported fixture failing extraction remains HOLD.
S-A is standalone ingestion/chunking/indexing modules and isolated tests/docs only: no shared config, kit, G4 or G5 edits and no integration-pass claim. S-B starts only after G4 and G5 are merged on master, with exact SHAs and actual exported interfaces recorded.
Shared config/schema/strings/literal-scan/store/router changes use explicit, sequenced owner handoffs, never concurrent writers. Consume G5 types in S-B; do not implement substitute publication/cache systems.
DONE requires all acceptance rows below, no wrong numbers, no privacy/security failure, offline operation and OWN-10 evidence. Missing or skipped required evidence is HOLD; deferred features must be visibly unavailable.

## S-A / S1 — Scout first, freeze evidence, build standalone modules

1. **S1 step 1, before any code:** perform OWN-23 reuse scout and RR-CHAL-1 on Windows Python 3.12. Record exact versions, licences including weights/transitives, wheel tags, hashes, compressed/installed bytes, offline artifacts and measured CPU/RAM alongside the pinned GGUF; PM freezes numeric byte/RAM caps and approves the selected closure.
2. Parser order: lightweight non-torch `markitdown`, `openpyxl`, `python-docx`, `pypdfium2` or `pdfplumber` first; never PyMuPDF/AGPL. Docling is eligible only when an independently frozen required fixture demonstrates the lightweight gap AND its full closure meets the PM byte/RAM caps.
3. Select a small quantized multilingual ONNX embedding model through verified fastembed Windows support and measured footprint; do not assume a model is supported from its name. Pin tokenizer/model/format/licence/hash; no default selection of large bge-m3/Qwen weights. Review the separate offline reranker artifact needed for G6 ablation under the same caps.
4. Reuse `R/tools/manifest.py`, `model_adapter.py:build_offline_env`, `sensitive.py:normalize_digits`, SQLite FTS5 and existing G3/G5 lifecycle patterns. Record actual reused paths in `G6-REUSE-SCOUT.md`; S-A only reads existing helpers.
5. Freeze independent source bytes, exact logical-order Unicode text, locators/cells, numeric expectations, qrels, semantic subset and metric formulas/denominators before product implementation or tuning. No oracle may call product extraction, normalization or retrieval helpers.
6. Allowed files: `G6-REUSE-SCOUT.md`, `G6-DOCS-CONTRACT.md`, `G6-MANUAL-DRAFT.md`; `R/tests/fixtures/g6/**`, `R/testsupport/g6_oracle.py`, `R/tests/test_g6_*.py`; new standalone document-ingest/evidence/hybrid-retrieval modules.
7. Fixtures include DOCX/PDF/XLSX mixed Arabic/Latin text, Arabic-Indic digits, exact row/column alignment; XLSX merged cells, hidden sheets/rows, percent/currency/date formats and cached/uncached formulas. Preserve original text; normalize digits only in search representation.
8. Freeze hidden-sheet/row exclusion; retain merged-range anchors and display/value semantics. Unknown/stale formula results refuse numeric claims; `None` never becomes zero. Never execute macros, formulas, embedded commands or external links; bound parsing/decompression/resources.
9. LanceDB is eligible only after ACL-prefilter, delete/tombstone, real-kill recovery and footprint/offline entry checks. On failure select generation-scoped SQLite blobs plus numpy exact cosine over ACL-prefiltered IDs; run equivalent lifecycle checks. LanceDB failure alone must not deadlock G6.

## Evidence and retrieval contract

Freeze document/version/source IDs, content hash, authority/effective date, ACL resource, extraction/completeness status, original text, search text, separate non-quotable structural metadata and page/paragraph/table/sheet/cell/span locators.
PDF citations use verified pages/spans; DOCX uses paragraph/table locators unless deterministic page mapping exists; XLSX uses sheet/cell ranges. Title/heading/sheet metadata cannot become a source quotation or fabricated numeric evidence.
Wire `documents.role_scope_from_folder`, `documents.folder_scopes` and `documents.authoritative_folder`: unlisted folders are admin-only subject to explicit DENY; parent DENY wins; non-authoritative documents cannot silently override structured authority/grain rules. Rule extraction remains disabled.
Authorization precedes FTS/vector candidate selection, RRF, reranking, model context and cache; never global top-K then ACL filtering. Recheck current authorization/deletion before release.
S-B binds chunks/indexes to G5 published generation and all source watermarks; consumes SourceCapture/Completeness, PublicationResult, AnswerHandoff and complete CacheIdentity including mode, approved_sources, mask_enabled and hidden_names_key.
Failed extraction cannot masquerade as complete capture, prune prior evidence or advance a watermark. Preserve G5 historical-age limits and unconditional POC latest refusal; stale prior generations are never relabelled current.

## S-B / S2 — Integrate and prove the whole gate

After G4+G5 merge, integrate through actual G4 routing/verifier/PolicyGate and G5 publication/cache/release checks; prove refresh/delete/revoke/rollback/warm-cache behavior for documents and mixed answers.
Allowed additions: `R/proofs/prove_g6_docs.py`, `G6-EVIDENCE.md`; narrow coordinated integration/config/schema/strings/literal-scan edits. Computed metrics remain deterministic G4 results; document quotations retain exact attribution.
Run lexical-only, hybrid and hybrid+real-reranker on identical held-out questions/corpus/ACL/candidate settings; export raw ranked IDs, scores, relevance labels, configuration and separate measured timings.
Freeze before implementation: shipped hybrid Recall@5 >= `evaluation.retrieval_recall_at5_min_pct` (85% default); aggregate AND each nonempty DOCX/PDF/XLSX/Arabic-English slice must not regress Recall@5 or nDCG@10 against lexical.
On a separately frozen nonempty paraphrase/semantic subset, hybrid must strictly improve Recall@5 over lexical, with traces showing vector-retrieved relevant evidence. Equal aggregate scores or constant/inert embeddings cannot pass.
Actual reranker OFF/ON ablation remains required G6 evidence; absence is HOLD. `retrieval.rerank_enabled=false` remains shipped/default; G7 owns the hard quality-plus-latency enable gate.

## Acceptance mapping

| G6 requirement | Required evidence; failure means HOLD |
|---|---|
| CORE-DOC-01 / supported formats | Nonempty DOCX/PDF/XLSX through production ingestion and G4 answers; truthful corrupt/encrypted/image-only refusal; no silent partial publication. |
| Tables, spans, mixed-language data | Exact original Unicode, PDF pages, DOCX locators, XLSX cells/format semantics; all frozen formula/merged/hidden/RTL cases; zero incorrect quotations or numbers. |
| CORE-HYB-01 / baseline | Frozen qrels, raw rankings, 85% configured absolute floor, aggregate/per-slice non-regression and strict semantic-subset gain. |
| CORE-RERANK-01 | Real offline OFF/ON quality/latency ablation, artifact provenance and default-OFF decision; G7 enable dependency recorded. |
| CORE-EMB-01 / offline provenance | Real local embeddings/GGUF; cold/warm/missing-artifact checks; child offline environment, zero runtime downloads; complete approved licence/hash/size inventory. |
| ACL, lifecycle, unsupported behavior | Folder scopes/authority, prefilter and release checks, selected store kill recovery, revoke/delete/cache/rollback cases; required supported failures cannot be reclassified away. |

## OWN-10 settings and G6/G7 split

Set POC defaults/recommendations `documents.ocr_enabled=false`, `documents.extract_rules=false`, `retrieval.contextual_prefix=false`; reject attempts to enable deferred behaviors with clear unavailable guidance. Prove false means no OCR/rule/LLM-prefix invocation; deterministic metadata remains separate.
Add `retrieval.embedding_model_path`: type path; default/recommended `models/embedding`; admin label “Local embedding model folder”; description/help “Folder containing the approved offline embedding model; no download occurs”; screen Settings > Model; group retrieval; tier Advanced; safe domain existing local manifest-verified directory, no URL/UNC path, tokenizer/model compatibility required. Missing/mismatched artifacts fail closed.
Reuse documented chunk/top-k/fusion/context/file-size settings and ranges; effective context must fit the real model. Freeze full metadata for any new operational cap before implementation; prove save/reload/runtime effects and literal scan.

| Backlog ID | G6 owns | G7 owns |
|---|---|---|
| BL-PLAN-G7-01 | Export stage timings/failures with raw runs. | Always-on timing/failure log, shared hardware harness, p50/p95 and local-vs-approved-GPT comparison. |
| BL-PLAN-G7-02 | Frozen qrels and raw ranked-ID/score JSON. | Precision@k + MRR, report-only. |
| BL-PLAN-G7-03 | Artifact feasibility/provenance, real ablation, default OFF. | Hard latency+quality enable gate and size/licence confirmation. |
| BL-PLAN-G7-04 | Deterministic best-first ordering, stable ties and rank/score export. | First/middle/last sensitivity and ordering setting on the real ~0.5B model. |
| BL-PLAN-G7-05 | Exact source spans and verifier outcome export. | Rule-based faithfulness; no LLM judge. |

## v1→v2 changes and exit

- F1: absolute floor, per-slice non-regression and strict semantic gain; F2: false contextual-prefix behavior plus separate structural metadata.
- F3: frozen XLSX/RTL/Unicode traps; F4: folder scope/authority wiring, extract_rules deferral and complete embedding-path metadata.
- F5: lightweight/ONNX selection, measured caps, OCR deferral and explicit SQLite/numpy fallback; F6: standalone S-A, merged G4+G5 S-B and existing-helper reuse.
- PLAN-IMPROVEMENT: five-row ownership split and two-session scope trim. Carry BL-PLAN-G8-01 thumbs, BL-PLAN-G8-02 source line and BL-G5-04 startup/wake wiring to G8; do not duplicate them.
- Exit records revision/fixture/oracle hashes, nonempty counts, raw metrics/ablation, exact evidence and ACL/lifecycle/offline traces, dependency decision, OWN-10/manual proof and review dispositions. Affected tests locally; full suite on authorized private Windows CI.
- Authorization boundary: plan only; no implementation, kit edit, commit, push, CI submission or closure authorized here. PM must record OCR/rule/prefix backlog entries and approve plan scope; no required gate evidence is deferred.
