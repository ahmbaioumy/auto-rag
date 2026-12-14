WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Batch B1 — reconcile plugin contract docs, quarantine the stale formula annex, and make the POC harness checks honest. No product code (no plugin implementations, no new databases).

Kit: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\  (K = auto_rag_v6_4_agent_kit\, I = K\CX_Knowledge_Assistant_Build_Kit\)
Evidence: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\ batch4.md, batch5.md, crosscheck.md, stamp-astra.md, stamp-sonnet.md

## STEP 0 (mandatory, before any edit)
Byte-copy K to C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_batchB1\auto_rag_v6_4_agent_kit\ . Count files equal. Never edit the backup.

## Allowed File Scope
- I\docs\DOMAIN_PACK_CONTRACT.md, I\domain\packs\contact_center_wfm\plugins\SPEC.md, I\domain\packs\contact_center_wfm\manifest.yaml, I\domain\packs\contact_center_wfm\definitions.yaml (ONLY the diagnosis effect_field names around :3595-3625 — no KPI/formula edits)
- K\business_formula_library\README.md, coverage-and-limitations.md, cc-wfm-crosswalk.json (notes/flags only; do NOT edit cc-wfm-reference-annex.json or cc-wfm-reference-catalog.md content)
- I\poc\v6_1_core_validation\run_core_harness.py, I\poc\v6_validation\validate_fixtures.py, I\poc\mock_website\mock_intranet.py, I\poc\generator\build_golden.py (ONLY the sqlite open call), I\tests\test_upstream_regressions.py
- I\docs\PRD.md (ONLY the stale "185 settings" count at ~:691 and its D28 mention, recount from config.schema.yaml)
- I\docs\OPEN_ITEMS.md (add short status notes for what B1 fixed / what stays open)

## Fixes
B1-1 Plugin contract: DOMAIN_PACK_CONTRACT.md:83-87 vs plugins\SPEC.md:7,16 vs definitions.yaml diagnosis effect_field names (volume_effect, aht_effect, staffing_effect) disagree. SPEC.md is the reference (its Erlang C vectors were verified correct). Align the contract text to SPEC signatures (args e.g. channel vs concurrency; decompose(window) outputs) and rename the definitions.yaml effect_field values to SPEC's actual output names (or add those output names to SPEC if SPEC is silent — say which). One consistent signature set in all three files.
B1-2 manifest.yaml:16-18: keep the 3 plugin entries but mark each status: planned_not_implemented (sha256 intentionally empty until built under the gate process). If the pack validator rejects an unknown key, use a YAML comment instead and say so.
B1-3 Formula library: README + coverage-and-limitations: add a clear "HISTORICAL / NON-AUTHORITATIVE" notice: the annex is pack v2.0, the WFM pack definitions.yaml v2.0.1 is authoritative; list the known stale items (Erlang C chat/video concurrency scaling, video support, FORECAST_ACCURACY = 100% - WAPE, MAPE-derived WAPE target/benchmark B10, annex hash points at missing auto_Ragv5.zip); catalog shows formulas for only ~12 of 180 KPIs (recount and state the number). In cc-wfm-crosswalk.json flag WFM-013 as mapped to the variant the pack advises against (add a note field; JSON must stay valid).
B1-4 Honest checks (static evidence in batch5.md / crosscheck.md):
  - run_core_harness.py ~:112-132 CORE-FRESH-01: make it a real test — put an entry in the cache keyed by the old watermark/epoch, bump watermark/ACL epoch, assert the old entry is NOT served (lookup with new key misses AND the stale entry is invalidated/ignored). If a real test is not feasible without product code, rename/relabel it as a structural smoke check in the code AND in results output.
  - validate_fixtures.py ~:226-238 ("failed stage leaves active snapshot unchanged", replay/dict-vs-itself): make it stage a real change that fails, then assert the active snapshot is unchanged; otherwise relabel as structural smoke. Also fix the check-count mismatch (~:163 returns 7, only 6 made).
  - mock_intranet.py :42,:103 and build_golden.py :21: open sqlite read-only (file:...?mode=ro, uri=True).
  - test_upstream_regressions.py :18,:21,:66: fix the latent nested-transaction problem (explicit isolation_level=None or remove redundant BEGIN) and add the missing success-path case for failed-poll publication so the test exercises both branches; make it collectable by unittest discover (TestCase class) if it is not.
B1-5 PRD.md "185 settings": recount keys in config.schema.yaml and correct the number (and the D28 mention if it states a count).

## Do Not Touch
- Anything outside scope; never K\00_OPUS_HANDOFF.md, ZIP, INDEX.md, MANIFEST.sha256, *BASELINE*.txt, build_v6*_bundle.py; no regeneration of databases, goldens (golden_questions.md, reference_sql.sql, *.sqlite) or the SQL scripts.
- Do NOT run build_v64_bundle.py. No pip/installs, network, git, commits.
- Do not leave new files in the kit (delete any __pycache__ you create; if run_core_harness.py rewrites poc results*.json, restore them byte-for-byte from the backup after running unless your change intentionally alters reported check names — then report the diff).

## Gate Commands (from I\, report output; run the same commands on the backup for comparison where useful)
- python -m unittest discover -s tests -p "test_*.py" -v
- python poc\v6_validation\validate_fixtures.py
- python poc\v6_1_core_validation\run_core_harness.py
- python tools\check_agent_skills.py ; python tools\check_v63_readiness.py ; python tools\check_v62_kit.py
- python domain\packs\contact_center_wfm\... validate_pack.py if present (find it) and check_erlang.py if present
- python -m json.tool K\business_formula_library\cc-wfm-crosswalk.json ; YAML parse of manifest.yaml and definitions.yaml (PyYAML)

## Acceptance Criteria
1. Backup complete (counts equal).
2. B1-1..B1-5 done, each with file:line.
3. All gates pass; any failure shown with output and classed pre-existing vs new (compare with backup).
4. Recursive compare vs backup: only in-scope files changed; no new/stray files.
5. Expected: MANIFEST/ZIP stale — report only.

## Report Contract
VERDICT: pass | fail
CHECKS RUN: n/total
CHANGES: B1-1..B1-5 — file:line — one line each (state real-test vs relabelled for each B1-4 check)
CHANGED FILES: list from recursive compare
GATE OUTPUT: short, with before/after where it differs
FINDINGS: - [blocker|major|minor] ... — evidence
NEXT ACTION: one line
