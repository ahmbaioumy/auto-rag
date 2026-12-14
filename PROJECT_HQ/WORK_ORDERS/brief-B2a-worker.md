WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Build WO-B2a exactly per the frozen scope (3 contact_center_wfm plugins + tests + manifest/SPEC/OPEN_ITEMS updates).

Usage gate reading (for the kit's session usage gate, supplied by PM at dispatch 2026-12-14): agy Gemini pool OK, no limit on record; GPT 5h remaining 100%, weekly remaining 61%. You may proceed.

## Read first (authoritative)
- Frozen scope: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-B2a-scope.md — verify SHA-256 = 4fdbe876f9655254efb4f60fdf7e0b7475d5e287cd20465c8bd703e7581e3d2c. If different: STOP, edit nothing, report.
- PM handoff: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-B2a-handoff.md (includes 4 implementation notes — follow them).
- Kit root I = C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\ ; plugins/SPEC.md, docs/DOMAIN_PACK_CONTRACT.md:83-104, docs/DIAGNOSTIC_VALIDATION.md, docs/PLUGIN_SECURITY_MODEL.md win over any paraphrase.

## Step 0 — handoff check (before ANY kit edit)
Build a review-record JSON in C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-B2a-review-record.json following I\docs\V6_3_REVIEW_RECORD_SCHEMA.json and I\examples (use the handoff file + the two panel votes; scope hash above). Run from I: `python tools/check_review_record.py --preflight <file>` then `--handoff <file>` (check the tool's own usage for exact flags). If either fails for a reason other than a formatting fix you can make in that JSON, STOP and report.

## Step 1 — backup
Copy C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit to C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_B2a\auto_rag_v6_4_agent_kit (full copy) before editing.

## Step 2 — build
Only the deliverables listed in the scope (erlang_c.py, driver_decomposition.py, backlog_flow.py, SPEC.md append, tests/test_wfm_plugins.py, manifest.yaml:15-19, docs/OPEN_ITEMS.md two notes). Test fixture rows for P1–P5: read ONLY via sqlite3 uri `?mode=ro` from poc/database/cc_poc_reference.sqlite, embed inline, cite the query in a comment. NO_BUILD rule: if a SPEC/DV vector cannot be reproduced without contradicting the docs, stop and report the exact vector, your number, and the doc line.

## Do Not Touch
Everything else: definitions.yaml, goldens, databases (no writes), MANIFEST.sha256, ZIP, INDEX.md, engine/core code. Never run build_golden.py, run_core_harness.py, build_v64_bundle.py (any mode). No installs, no network. Do not commit. Delete any __pycache__ you create.

## Gate commands (from I)
- python -m unittest discover -s tests -p "test_*.py"   (55 existing still OK + new)
- python domain/packs/contact_center_wfm/tools/check_erlang.py   (ALL PASS)
- python domain/packs/contact_center_wfm/tools/validate_pack.py domain/packs/contact_center_wfm/definitions.yaml   (PASS)
- sha256 of each plugin file == manifest.yaml value (tested inside test_wfm_plugins.py)

## Report (compact)
VERDICT: pass | fail | no_build
CHECKS RUN: n/total with one line of output each
FILES CHANGED: list
VECTOR RESULTS: Erlang C table, P1–P4 terms vs DIAGNOSTIC_VALIDATION.md:65-70, P5 7471 vs 4841
DEVIATIONS / OPEN QUESTIONS: each with file:line
NEXT ACTION: one line
