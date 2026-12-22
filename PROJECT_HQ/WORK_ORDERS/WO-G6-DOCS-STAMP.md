# WO-G6-DOCS — PM Plan Stamp

- PM: Opus PM, 2026-12-21. Authority: Opus PM approves plan v2 for build under `OWN-20`, Lean bar 2026-12-21 (`07_DECISIONS_LOG.md`).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G6-DOCS-plan-v2.md`, SHA-256 `722d0ee6033feb41dc7a619543de935e0c640ef4c866bde4eda557821df96ad5` (frozen; changes need a new version and a new stamp).
- Tier: F (document ingestion, ACL-prefiltered hybrid retrieval, offline embeddings/reranker, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: plan author GPT Astra (`gpt-6-astra`). Plan challenge agy Gemini Neon (`run-G6G9-planchal`): v1 BREAKS → v2 (`run-G6G9-plan-v2`) → verify-only re-check (`run-G6G9-planverify`): HOLDS, all `GATE-BLOCKING` closed.
- Builder lane & Rule A7: G6 builder lane GPT Luna (`A7` ok: GPT Astra planned, not Luna). S1 step 1 = `OWN-23` reuse scout + dependency/licence/size/offline review before any code; DB tests + commits by agy Hydrogen. Never review own work; result challenger must NOT be GPT Astra (planner) — use a Claude-family challenger.
- Scope highlights: supported text-bearing DOCX/PDF/XLSX with exact spans/tables/Unicode/RTL; image-only PDFs refused truthfully (`documents.ocr_enabled=false`, `documents.extract_rules=false`, `retrieval.contextual_prefix=false`); ACL-prefiltered FTS5/vector hybrid retrieval with real offline ONNX embeddings (`retrieval.embedding_model_path`) and real offline reranker OFF/ON ablation (`retrieval.rerank_enabled=false` shipped/default until G7 hard gate); `OWN-10`/`19` compliance and `G6-MANUAL-DRAFT.md`.
- Sequencing: S-A builds standalone ingestion/chunking/indexing modules and isolated tests/docs after S1 step 1 PM cap/closure approval. S-B starts only after G4 and G5 are merged to `master`, with exact SHAs and exported interfaces recorded.
- Gate rules: zero internet runtime egress; bind `127.0.0.1`; standard-user `single_pc` (`OWN-19`); affected test modules locally, full suite on private Windows CI; back up kit edits to `_backup_before_G6/` and validate with `build_v64_bundle.py --check` only; never run `build_golden.py` or `run_core_harness.py`.
- Approved to start: S-A (starting with S1 step 1 `OWN-23` scout); then S-B after G4+G5 are merged to `master`.

## v2.1 STAMP 2026-12-22 — S-B1 STEP 0 ONLY

- PM: Opus PM + top PM, 2026-12-22.
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G6-DOCS-plan-v2.1.md`, SHA-256 `cfb983c775a44f9c8a5a2f700d762c3f18345ca29580ce1f394000a8c3db47fd` (after the last edit; amends the v2 stamp — v2 remains for unchanged parts).
- Reviews: GPT Sol dependency audit `run-G6-sol-dep-v21`; re-checks `run-G6-sol-recheck2`, `run-G6-sol-recheck3b`; agy Neon verbatim check `run-G6-neon-verbatim`; undo test `run-G6-undo-test` (reverted copy = Sol-reviewed sha `cf2cc9b597b857e3f3bbca806c762f289c03e001de4f7a3b6ddfbd0826a3a3ba`, LF).
- SCOPE: STEP 0 ONLY; the rest of S-B1 starts after step-0 results + audit (Sol judges the step-0 RESULTS; no more plan-text rounds).
- THREAT BOUNDARY (verbatim): "The threat is unintended network use (telemetry, downloads, a document pulling a remote file) by hash-pinned, unmodified libraries, plus hostile DOCUMENTS. It is not a deliberately malicious library that hides itself; pinned hashes and publisher checks cover that part. Within that boundary Sol's three texts apply in full: (A) before/after inventories + load/unload record from start to teardown; (B) list the dynamically resolved network functions the shipped DLLs can reach (strings/GetProcAddress names, WSAIoctl → ConnectEx); instrument or show unreachable; (C) for WinRT/COM/RPC/pipes: static evidence per shipped DLL + a runtime record that none is started by our workers. If one route can't be shown within reason: HOLD to the top PM with the route named and the enforcement option's cost. Never written as 'zero sends proven'."
- PREFERRED METHOD (pending reproduction `run-netscout-repro`): parser and embedding workers in a zero-capability Windows AppContainer (standard user), with UDP and file-access probes; A–C then supporting evidence.
- TIME LIMIT: one working session for the proof harness, then report proven / not proven.
- Builder: agy Helium; step-0 audit: GPT Sol (Helium wrote v2.1 text + evidence). Size = installed bytes by component; > 350 MB provisional = top PM decision.
- Standing rule: copy before every plan edit; local commit after each edit round.

## Top PM notes 2026-12-22 (stamp notes only, no plan edit)
- v2.1 stamp allows S-B1 STEP 0 ONLY; the rest after the step-0 results + audit. Sol re-check PASS -> S-B1 step 0 with agy Helium; step-0 audit Sol (A + B together).
- AppContainer (zero-capability, parser + embedding workers, UDP + file-access probes) is the PREFERRED method; A-C supporting. Fail closed: if the container cannot start, the local worker/model is not started without it, with a clear message; pre-pilot check on the real PC (G10 list). `llama-connect.exe` excluded from the package and `--connect/--rpc/--model-url/-hf` stripped; Job Object limit 1.
- SIZE: 409 MB accepted; new ceiling 450 MB installed for add-ons; pip NOT shipped (397 MB); RAM ceiling 1 GB still to be measured. Size = installed bytes.
- Deps, S-B1 items (onnxruntime + tokenizers directly, 12 wheels (manifest selected_wheel_count), pad id from `tokenizer.json`), chunking approval (c63db61 with changes), DOCX/PDF/XLSX as exit criteria, F2 ruling, step-0 round-3 finding (retry worker `rw.teardown()`), three-state proof (blocked / not blocked / inconclusive = not passed, app says "not confirmed on this PC"): see `07_DECISIONS_LOG.md`. Each G6 kit step text goes to the top PM first.
