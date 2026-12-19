# G3-EVIDENCE: live proof of the knowledge layer (WO-G3-KNOW S6)

Tested revision: HEAD `f0e4a31` (`wo-g3-know-step-5b-r6`) plus the S6 working tree. Every proof part file records HEAD and the SHA-256 of each bound source file (`run_info.revision`); `--part all` refuses a part whose bound hashes differ from the files on disk. The S6 commit `wo-g3-know-step-6` contains exactly those bound files.
Authority: `WO-G3-KNOW-S6-DESIGN.md` (scout design + the 10 plan-challenge amendments, PM-accepted 2026-12-19). Scope: synthetic fixture and the committed live G2 snapshot file; the proof opens no SQL Server connection (the guard refuses it and the proof records that it did).

## 1. Environment
- Standard user session (recorded per proof process, check `offline_guards`: `standard_user: true`, no elevation).
- Python: `autorag_staging\python\python.exe` (3.12), `PYTHONPATH` = repo root, no new dependency (pip freeze before = after, section 5).
- Every proof process (including each of the six publisher children and each recovery child) installs the offline guard first: sockets, the SQL connector and `discovery.scan` are refused; the proof records the refusal as measured, not assumed. Guard scope: this Python process only.

## 2. Proof commands (exact; each in the foreground, under the part cap of 540 s)
```text
python -m autorag.proofs.prove_g3_knowledge --part metrics     -> PASS, 12 checks, 13 s
python -m autorag.proofs.prove_g3_knowledge --part lifecycle   -> PASS, 27 checks, 162 s
python -m autorag.proofs.prove_g3_knowledge --part live        -> PASS, 11 checks, 57 s
python -m autorag.proofs.prove_g3_knowledge --part repeat      -> PASS, 9 checks, 77 s
python -m autorag.proofs.prove_g3_knowledge --part inventory --run <label|exit|junit|command> ...   -> PASS, 15 suites, 2355 test records
python -m autorag.proofs.prove_g3_knowledge --part all         -> PASS, no problems
python -m autorag.proofs.prove_g3_knowledge --part finalize    -> PASS, 0 files with hits
python -m autorag.proofs.prove_g3_knowledge --part verify      -> PASS, 17 listed, 0 mismatched
python -m autorag.proofs.prove_g3_knowledge --part final_scan  -> read-only, run last (see REPORT.md)
```

## 3. Evidence files (`PROJECT_HQ/WORK_ORDERS/g3_evidence/`, LF-only UTF-8 without byte-order mark)
- `proof_part_metrics|lifecycle|live|repeat.json`: one file per part: every check with its numbers, the expected check ids, phase seconds, revision binding.
- `proof_g3_knowledge.json`: the aggregate (joins the four parts; missing, failed, stale or over-cap part = FAIL).
- `resolve_vectors.json` (17 vectors, key and oracle compared), `rollback.json`, `crash_inject.json` (six real process kills), `gen1_manifest.json`, `gen2_manifest.json`, `live_gen_manifest.json`, `live_import_summary.json`.
- `knowledge_report_gen1.html`, `knowledge_report_gen2.html`, `knowledge_report_live_g2.html`: the rendered knowledge reports.
- `test_inventory.json`: every pytest run (label, command, exit code, counts, junit file) and the tests that carry each amendment.
- `hidden_scan.json`: the hidden-name scan attestation (counts only) and the planted-leak self-test.
- `SHA256SUMS.txt`: checksums of every file above except itself. Its own SHA-256: `744de2fb7b7752b599da1ec5da2844be7e79aac51139c39abc0545d216a6b37d`. This markdown file is scanned for hidden names but is not checksummed (it quotes the checksums: not circular).
- Permitted volatile fields: only the `run_info` block (generated time, seconds, revision). The `repeat` part rebuilds both generations and the live generation in separate roots and compares payload files, manifests and reports byte for byte; no further field is excluded.

## 4. Results in numbers
- Metrics: 9 of 9 CORE-METRIC-02-G3 cases equal the frozen key and the independent oracle SQL on the same data (6 numeric cases compared three ways; CORE-METRIC-01 value 170675 equal in product, oracle, key and kit). Items come from published generation 1 (56 items). Refusals ran 0 SQL statements.
- Lifecycle: generations 1 and 2 verified; 17 of 17 resolve vectors; 18 asks compared with the oracle per generation, 0 mismatches; property loop 300 of 300 rounds, seed 20261219, 0 mismatches (outcomes: 127 resolved, 56 refused, 88 unknown, 29 expired or not yet effective).
- Six real publisher kills (one process per step, parent terminates after the readiness handshake, fresh process recovers): active generations `[1,1,1,1,2,2]`; concurrent reader observations 180, 179, 180, 179, 187, 176 (all nonzero), never a mixed generation; per-step staging and orphan cleanup as expected.
- Rollback: full-answer bytes of gen1 after rollback equal gen1 before gen2; gen1 and gen2 differ; roll forward equals gen2; the next publish is v003 with v002 intact; corrupt active is refused; corrupt candidate is skipped; no valid candidate is refused with the active generation unchanged.
- Reports: gen1 476 items, gen2 477 items, live 981 items; every item has a row, no item without a matching row; 2 untraceable items per generation shown as "cannot be traced" and never returned as current.
- Live G2 snapshot: 961 input edges, 961 stored and matched, 0 rejected, 0 with a hidden endpoint; 21 of 21 positive resolution controls resolved, 394 of 394 negative controls refused, 0 winners outside the independent eligibility set.
- Hidden names: the importer set is a subset of the independently enumerated set (fixture 3 of 8, live 11 of 14, 0 unexplained); every evidence file and this markdown scanned in 6 representations with 0 hits (counts in `hidden_scan.json` and the final read-only scan); the planted-leak self-test finds every planted kind and the clean control has 0 hits.
- Offline: guards active and measured in every proof process; dependency inventory unchanged in every part (59 distributions).

## 5. Other gates (commands and results are in REPORT.md)
Full pytest in parts (all 44 test modules, including the SQL tests), oracle tests, literal scan of the proof files, `check_kit.py` -> `KIT_CHECK_OK`, `build_v64_bundle.py --check` -> `V64_CHECK_OK`, pip freeze before/after equal.
