# Independent Plan Challenge — G7 (`WO-G7-PERF-plan-v1`) & G10 (`WO-G10-PKG-plan-v1`)

Read-only review of the two v1 plans in [result.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/run-G7G10-plan/attempt-1/result.json) against the binding Lean Bar, [V6_2_GATES_G0_G10.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md), [REUSE_MAP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md), [07_DECISIONS_LOG.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/07_DECISIONS_LOG.md), [BACKLOG.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/BACKLOG.md), G5's [G5-REFRESH-CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG-g5/PROJECT_HQ/WORK_ORDERS/G5-REFRESH-CONTRACT.md), and existing `autorag/` code. No files edited, no commands executed.

---

## Plan 1: `WO-G7-PERF-plan-v1` (Gate G7 — Speed & Accuracy)

### VERDICT: **breaks**

The plan has a solid measurement core, but it currently breaks on five gate-blocking issues: a G7/G8 settings-UI deadlock, an under-specified external-GPT/hardware-threshold gate that permits unfair or relaxed comparisons, duplicated reranker-gate ownership with G6 plus an unverified ~568M-param CPU-heavy reranker, an unstaged heavy dependency (`ranx`) where stdlib suffices, and an unclosed faithfulness denominator loophole.

### FINDINGS

1. **[GATE-BLOCKING] Circular/ambiguous dependency on G8 Settings UI (`OWN-10` G7 row)**
   - **Evidence:** `V6_2_GATES_G0_G10.md:14` (G7 requires actual settings page showing label, description, default, recommended, range, group, Basic/Advanced tier for every key + `engine/` literal scan); `WO-G4-QA-plan-v2.md:11` ("No settings UI exists in `autorag/`; settings UI save/restart proof and loopback web app belong to G8"); `WO-G7-PERF-plan-v1` Scope & S-B ("G8 owns settings UI implementation... deliver the G8 settings slice before G7 exit").
   - **Scenario:** If G7 executes before G8, either (a) G7 permanently stalls at S-B because no real settings page exists, or (b) a G7 builder invents a throwaway HTML/stub settings page outside G8's FastAPI shell to pass the G7 matrix check, which never exercises real save/restart persistence and diverges from G8.
   - **Suggested plan change:** Explicitly gate G7 S-B entry on G8's real FastAPI settings-page slice (or split G7 exit into `G7-BENCH-READY` + `G7-OWN10-UI-CLOSE` after G8's settings route lands) and explicitly forbid any throwaway/stub settings page.

2. **[GATE-BLOCKING] External GPT comparison & hardware-tier latency thresholds can pass unfairly or vacuously**
   - **Evidence:** `V6_2_GATES_G0_G10.md:14` (same questions/corpus/ACL, threshold not met = HOLD); `07_DECISIONS_LOG.md:7,15-16,24` (P1, OWN-12/13, Q1: dev PC is slow/initial, target/high-spec PC is final proof; external GPT allowed only offline/human-operated on synthetic data); `G0-EVIDENCE.md:7` (`dev_pc_only`, 15.84 GB RAM, 8 cores).
   - **Scenario:** (a) **Parametric-memory leak / prompt mismatch:** The plan freezes evidence packets and questions, but does not require fictional/nonce synthetic entities or a machine-verified manifest binding `(question_set_sha256, evidence_packet_sha256, prompt_template_sha256, external_model_id, run_date)`. External GPT can answer generic/real-world synthetic questions from pretraining even with identical packets, or run under a different system prompt, invalidating fairness. (b) **Self-chosen loose budgets:** S-A lets the builder freeze latency thresholds without requiring pre-run PM/owner sign-off tied to a named host tier (dev PC vs target PC), so a builder could set a 300s p95 budget on dev PC to force PASS.
   - **Suggested plan change:** Require PM/owner sign-off on numeric latency thresholds *per named host tier* before S-A begins; require synthetic-nonce/fictional-value fixtures for the GPT comparison so parametric memory cannot answer them; enforce a tamper-evident comparison manifest hash verified by `prove_g7_performance.py`.

3. **[GATE-BLOCKING] Duplicated reranker-gate ownership with G6 (`BL-PLAN-G7-03`) & CPU-unrealistic `bge-reranker-v2-m3` default candidate**
   - **Evidence:** `BACKLOG.md:26` (`BL-PLAN-G7-03` owned by `planned-G7`: "Hard latency+quality gate before the reranker can be enabled; confirm reranker size/licence offline"); `WO-G6-DOCS-plan-v1` S-B & Risks (also claims `BL-PLAN-G7-03` and defines its own reranker enablement rule); `REUSE_MAP.md:22` (`BAAI/bge-reranker-v2-m3`, Apache-2.0, off by default); `REVIEW-rag-paper-2026-12-21.md:18,43` (~568M params — larger than the entire ~0.5B Qwen2.5 GGUF at 491 MB in `offline_manifest.json:58`).
   - **Scenario:** G6 enables `retrieval.rerank_enabled=true` on a small G6 ablation fixture before G7's full-gate latency/concurrency gate runs, bypassing `BL-PLAN-G7-03`; or G6/G7 build conflicting enablement checks. Furthermore, `bge-reranker-v2-m3` (~568M params, ~1.1–2.2 GB ONNX unquantized) + `fastembed`/`onnxruntime` (none staged in `offline_manifest.json:1-496`) will heavily contend for CPU/RAM alongside `llama-server` on a standard-user Windows PC.
   - **Suggested plan change:** Assign `BL-PLAN-G7-03` **exclusively to G7** (remove from G6's enablement scope: G6 owns offline staging, licence/hash, and raw ablation with `rerank_enabled` locked `false`; G7 owns the single hard enablement gate). Explicitly expect `rerank_enabled=false` as the lean POC outcome unless a smaller CPU-viable Apache-2.0/MIT ONNX cross-encoder (e.g., `ms-marco-MiniLM-L-6-v2` ~22M params for English-only questions per `OWN-16`, if Arabic-source passage scoring holds) is PM-approved and passes both nDCG and CPU p95 budgets.

4. **[GATE-BLOCKING] `ranx 0.3.21` is unstaged and introduces heavy Windows offline wheel risk for ~30 LOC of stdlib math**
   - **Evidence:** `REUSE_MAP.md:29` (`ranx 0.3.21`, MIT); `autorag/manifests/offline_manifest.json:1-496` and `autorag/requirements-ci.txt:1-73` (`ranx` is NOT staged; only 25 lightweight wheels are staged).
   - **Scenario:** Staging `ranx 0.3.21` offline on Windows `cp312` pulls heavy native transitive dependencies (`numba`, `llvmlite`, `numpy`, `scipy`, `pandas`, `ir-measures`, etc.), risking wheel/ABI failures, bloated G10 package size, and burning S-A on dependency closure instead of gate proofs.
   - **Suggested plan change:** **Drop `ranx`** (record as evaluated, not adopted — same precedent as `dbt-semantic-interfaces` in `REUSE_MAP.md:41`). Compute Recall@k, nDCG@k, Precision@k, MRR, and p50/p95 in pure Python stdlib (`math`, `statistics`) verified against the plan's hand-worked independent oracle vectors. Zero new dependencies for G7.

5. **[GATE-BLOCKING] Faithfulness denominator and report-only metric boundary (`BL-PLAN-G7-02`, `BL-PLAN-G7-05`) not locked against vacuous PASS**
   - **Evidence:** `config.schema.yaml:2396-2434` (`retrieval_recall_at5_min_pct=85`, `faithfulness_min_pct=95`); `BACKLOG.md:25,28` (`BL-PLAN-G7-02` report-only Precision@k + MRR; `BL-PLAN-G7-05` rule-based faithfulness); `WO-G7-PERF-plan-v1` Independent oracle section.
   - **Scenario:** If an answerable question is refused or emits uncheckable claims that are omitted from the denominator, `supported / checked` can report 100% faithfulness while real answer utility fails; conversely, wiring Precision@k or MRR into the pass/fail predicate violates `BL-PLAN-G7-02` and the Lean Bar.
   - **Suggested plan change:** Freeze exact formulas in `G7-PERF-CONTRACT.md`: `faithfulness = supported_claims / (supported_claims + unsupported_claims + uncheckable_claims)` across all answerable document-based answers, paired with a separate 0-false-abstention / Recall@5 >= 85% check. Add an explicit negative test proving low Precision@k/MRR never fails the gate, while Recall@5 < 85%, Faithfulness < 95%, or any wrong number always produces `HOLD`.

6. **[PLAN-IMPROVEMENT] Outdated `BACKLOG.md` claim & redundant `performance_log.py` vs existing `audit.py`**
   - **Evidence:** `PROJECT_HQ/BACKLOG.md:24-28` already lists `BL-PLAN-G7-01..05` verbatim (contradicting the plan's claim that `BACKLOG.md` has only `BL-G3-01..09`); `autorag/engine/audit.py:1-80` already provides append-only SQLite `audit.sqlite`, `structlog`, and `_SENSITIVE_KEYS`/`_SENSITIVE_TEXT_KEYS`/`redact_string`; `REVIEW-rag-paper-2026-12-21.md:42` recommends reusing `audit.py`.
   - **Scenario:** Building a separate `R/engine/performance_log.py` duplicates redaction, SQLite retention, and `logging.keep_days` logic, creating a new PII-leak seam and extra surface to audit.
   - **Suggested plan change:** Cite `PROJECT_HQ/BACKLOG.md:24-28` directly (confirming `BL-PLAN-G7-01..05` are all owned by G7 exactly once). Extend `autorag/engine/audit.py` with a dedicated timing/outcome event record that bypasses `logging.level` filtering rather than creating a parallel logger.

7. **[PLAN-IMPROVEMENT] 2-session fit & shared-file build order with parallel G4 (starting 2026-12-22)**
   - **Evidence:** `WO-G4-QA-plan-v2.md:19-21,47` (G4 owns `answer_router.py`, `answer_verifier.py`, `policy_gate.py`, and sequenced edits to `config.py`, `config.schema.yaml`, `strings.en.yaml`, `test_literal_scan.py`).
   - **Scenario:** G7 currently packs protocol/oracle, timing logger, reranker gate, evidence-position ordering, faithfulness scorer, external GPT comparison import, AND G8 settings-page verification into 2 sessions while overlapping G4's files.
   - **Suggested plan change:** Cut gold-plating (drop `ranx`, reuse `audit.py`, defer any multi-strategy ordering beyond `best_first` to BACKLOG unless position test proves a deficit). Add an explicit build-order dependency table: G4 + G5 + G6 must merge before G7 touches `answer_router.py`, `answer_verifier.py`, `config.py`, `K/config/config.schema.yaml`, `K/config/strings.en.yaml`, or `autorag/tests/test_literal_scan.py`.

---

## Plan 2: `WO-G10-PKG-plan-v1` (Gate G10 — Portable Package & Bounded Pilot)

### VERDICT: **breaks**

The plan respects `OWN-19`, offline pinning, and separate human acceptance, but it breaks on five gate-blocking defects: an unresolved `OD-06` vs `OWN-19` backup-destination contradiction, a clean-host DPAPI trust-anchor break in `offline_manifest.json`/`manifest.py` plus unstaged G6/G8 package bloat, conditional hedging on `BL-G5-04` startup/wake wiring, non-vacuous proof gaps for clean-host PATH isolation and safe uninstall, and overloading 2 builder sessions with unbuilt backup/restore/quarantine engine code plus human-only pilot execution.

### FINDINGS

1. **[GATE-BLOCKING] Unresolved `OD-06` (company network folder) vs `OWN-19` (zero IT/admin for POC) backup contradiction**
   - **Evidence:** `07_DECISIONS_LOG.md:20` (`OWN-19`: zero IT/admin, zero share/NTFS permissions, zero firewall rules; violation = automatic audit FAIL); `07_DECISIONS_LOG.md:58` & `PUBLICATION_CONTRACT.md:147-153` (`OD-06`: backups + `revocation_ledger.jsonl` go to company network folder, never fall back to unencrypted local copy); `config.schema.yaml:2954-2965` (`backup.folder` default/recommended is still local `backups`).
   - **Scenario:** In S-B, either (a) the builder backs up to local `backups/` per `config.schema.yaml:2956` and silently violates `OD-06` off-box custody, or (b) the builder requires IT to provision a corporate SMB share + allowlist host and triggers an automatic `ENF-NOIT-012` / `OWN-19` FAIL.
   - **Suggested plan change:** Move OD-06 resolution out of RR-3 into a **mandatory pre-S-A owner/PM ruling**: define a zero-IT POC `single_pc` encrypted backup destination (e.g., an already user-writable off-box path/removable drive with AEAD encryption + separate-custody offline recovery key, zero IT tickets) and update `config.schema.yaml:2954-2965` + `PUBLICATION_CONTRACT.md` before S-B runs.

2. **[GATE-BLOCKING] Clean-host launch breaks on dev-PC DPAPI keyring anchor in `offline_manifest.json` + unstaged G6/G8 bundle size**
   - **Evidence:** `autorag/manifests/offline_manifest.json:53-63` (`qwen2.5-0.5b-instruct-q4_k_m` binds `"dpapi_keyring_service": "autorag_g0"`, `"dpapi_keyring_key": "qwen2.5-0.5b-instruct-q4_k_m"`, 491 MB); `G0-EVIDENCE.md:35` (`dpapi_anchors_verified: 0` when run without DPAPI flag); `autorag/tools/manifest.py:13-39` (strict exact-match licence allowlist); `offline_manifest.json:1-496` (currently 30 assets / ~760 MB — missing all G8 UI wheels and all G6 doc/embedding/vector/reranker wheels & weights).
   - **Scenario:** On a brand-new standard-user Windows profile (`CORE-PACK-01`), Windows Credential Manager has no `autorag_g0` DPAPI anchor. Reusing `manifest.py` as-is either (a) fails closed on first launch on every clean PC, or (b) skips DPAPI verification (`dpapi_anchors_verified: 0`), weakening tamper protection. Simultaneously, adding `docling` + `fastembed` + `lancedb` + `bge-m3` + `bge-reranker-v2-m3` + `FastAPI/Uvicorn/Jinja2/Chart.js/openpyxl` without a size cap can blow the portable ZIP/extracted footprint to 3–6+ GB and introduce unapproved transitive licences.
   - **Suggested plan change:** Define clean-host trust-anchor bootstrapping in `G10-PKG-CONTRACT.md` (verify archive/GGUF against bundled `manifest_anchor.sha256` on first run, enroll into local user DPAPI vault after verification, never silently pass with skipped anchor verification). Freeze a maximum compressed + extracted disk-size budget and require all G6/G8 wheels/weights to pass `autorag/tools/manifest.py` exact-match licence checks before S-A.

3. **[GATE-BLOCKING] Conditional hedging on `BL-G5-04` startup/wake wiring risks dropping the obligation between G8 and G10**
   - **Evidence:** `PROJECT_HQ/BACKLOG.md:20` (`BL-G5-04 | planned-app-shell | Application startup/wake must call the engine entrypoint run_startup_or_wake | autorag/engine/refresh_scheduler.py (g5-build)`); `Auto_RAG-g5/autorag/engine/refresh_scheduler.py:49-100`; `WO-G10-PKG-plan-v1` Scope ("Carry BL-G5-04 startup/wake wiring **if** shell/launcher lands here") & OWN-10 ("inspected BACKLOG.md has only BL-G3-01..09").
   - **Scenario:** G8 defers launcher/wake wiring to G10 while G10 treats `BL-G5-04` as conditional ("if shell/launcher lands here"), so neither gate wires `RefreshScheduler.run_startup_or_wake()` into actual app startup and Windows wake events, yet both pass.
   - **Suggested plan change:** Remove the "if" hedge and assign explicit split ownership: **G8** wires `run_startup_or_wake()` into the FastAPI app lifespan and surfaces stale/catch-up status; **G10** owns the packaged launcher startup/resume trigger and clean-profile sleep/wake/restart proof, formally closing `BL-G5-04` (citing `PROJECT_HQ/BACKLOG.md:20`).

4. **[GATE-BLOCKING] Clean-host isolation (`CORE-PACK-01`) and Uninstall lack concrete, non-vacuous negative proofs**
   - **Evidence:** `V6_2_GATES_G0_G10.md:17` (clean extraction, standard user, zero admin/network); `WO-G10-PKG-plan-v1` Contract & S-B.
   - **Scenario:** (a) Testing "clean profile" on a dev machine without scrubbing `PATH`/`PYTHONPATH`/`PYTHONHOME`/`VIRTUAL_ENV` and asserting `sys.executable` + `autorag.__file__` live inside the extracted folder lets the launcher silently import system Python or the dev repo checkout (vacuous PASS). (b) Uninstall without an independent pre/post snapshot of `(files, sibling_canary_file, schtasks, keyring, running_pids)` can either leave orphan `llama-server`/Python processes, scheduled tasks, or `keyring` entries, OR delete a user's adjacent non-app file.
   - **Suggested plan change:** Require S-B clean-profile proof to run under a stripped `PATH` (no system Python/repo on path), inside a path containing spaces and Unicode, asserting `sys.executable` and `autorag.__file__` resolve strictly under the extracted root. Require uninstall proof to check both retain-data and delete-data modes against an independent pre/post snapshot including a non-app sibling canary file that must survive untouched.

5. **[GATE-BLOCKING] Mixing human-only Stage 1 pilot (`CORE-REPORT-01`) and unbuilt backup/restore DR engine into one 2-session builder plan**
   - **Evidence:** `V6_2_GATES_G0_G10.md:17,19,23` (G10 human acceptance is human-only, separate per P4 stage); `PUBLICATION_CONTRACT.md:145-171,196` (AEAD backup, recovery-key wizard, `revocation_ledger.jsonl`, `QUARANTINE_RECONFIRM`, `PUB-P4-010`); `WO-G5-REFRESH-plan-v2.md:70-99` & `WO-G9-SEC-plan-v1` (neither builds AEAD backup/restore or `QUARANTINE_RECONFIRM`).
   - **Scenario:** (a) S-B mixes engineering delivery with a multi-day human pilot, risking either premature builder sign-off on synthetic/agent walkthroughs or an open-ended builder session; `PUB-P4-010` (blocking Stage 2 without named users/exit criteria) is also omitted from the acceptance table. (b) Assuming backup/restore + `revocation_ledger.jsonl` + `QUARANTINE_RECONFIRM` already exist ("actual backup/restore integration paths frozen in contract") when no prior gate built them will blow the 2-session builder budget in S-B.
   - **Suggested plan change:** Split G10 explicitly into **`G10-ENG`** (2 builder sessions: S-A package assembly/manifest/launcher/uninstall; S-B clean-host proof, rollback, backup/restore/quarantine, `PUB-P4-010` guard, support bundle) and **`G10-PILOT`** (human-only Stage 1 WFM pilot execution + owner sign-off in `G10-PILOT-RECORD.md`). Confirm in RR-1 whether backup/restore engine code is built before G10 or explicitly scoped into G10 S-B (cutting any non-essential packaging polish to BACKLOG).

6. **[PLAN-IMPROVEMENT] Dependency realism & shared-file build order**
   - **Evidence:** `REUSE_MAP.md:28,33,73` (`python-build-standalone` + offline wheelhouse + `FastAPI/Uvicorn/Jinja2/htmx/Chart.js/openpyxl` + `keyring` + `psutil`; `PyInstaller` avoided); `autorag/pyproject.toml:1-20` (already excludes `autorag.testsupport*`).
   - **Scenario:** `python-build-standalone` + wheelhouse is the right offline choice for standard-user Windows (avoids PyInstaller AV false positives and GPLv2 notices), **provided** `autorag/pyproject.toml`, `autorag/manifests/offline_manifest.json`, `autorag/tools/manifest.py`, `autorag/engine/config.py`, `K/config/config.schema.yaml`, and `K/config/strings.en.yaml` are updated strictly after G4, G5, G6, G7, G8, and G9 merge.
   - **Suggested plan change:** Add a shared-file build-order table locking G10 behind G3–G9 merges, and explicitly verify that `autorag/testsupport*` and `autorag/tests*` are absent from the built portable archive (extending `pyproject.toml:20` exclusion check to the ZIP allowlist oracle).

---

## RUN REQUESTS (for an authorized runner — none executed here)

1. **RR-CHAL-1 (G7/G10 dependency & size inventory):** On the target Windows PC (after G6/G8 reuse scouts freeze exact versions), measure compressed wheel + extracted disk size and CPU-only inference/rerank latency for `fastembed` + `bge-m3` + `bge-reranker-v2-m3` (and a lighter ~22M ONNX reranker if needed) + `docling` + `lancedb` + G8 UI stack alongside `qwen2.5-0.5b-instruct-q4_k_m.gguf` (`491 MB`). Confirm every transitive wheel passes `autorag/tools/manifest.py` licence checks.
2. **RR-CHAL-2 (G10 clean-host DPAPI probe):** Run `autorag.tools.manifest --verify` on a fresh Windows user profile with an empty Credential Manager to confirm current failure/skip behavior for `dpapi_keyring_service: autorag_g0` (`offline_manifest.json:61-62`) before freezing `G10-PKG-CONTRACT.md`.
3. **RR-CHAL-3 (Backup/restore code audit):** After G5/G8/G9 merge to `master`, verify whether AEAD backup, offline recovery-key wrap/unwrap, `revocation_ledger.jsonl`, and `QUARANTINE_RECONFIRM` exist in `autorag/engine/` so G10 S-A/S-B scope is sized accurately.

---

## NEXT ACTION

Return both plans to the planner for **one v2 revision pass** incorporating the 5 `GATE-BLOCKING` fixes in `WO-G7-PERF-plan-v1` and 5 `GATE-BLOCKING` fixes in `WO-G10-PKG-plan-v1` (plus PM/owner rulings on: G7 host-tier latency budgets, G7/G8 settings-UI sequencing, `BL-PLAN-G7-03` exclusive G7 ownership, `BL-G5-04` G8+G10 split, and `OD-06` vs `OWN-19` POC backup destination) before PM plan stamp.
