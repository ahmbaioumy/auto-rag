WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Kit fix batch K1 — record phase-2 review results in the kit (docs/skills/roles only; NO product code).

Usage gate reading (PM, 2026-12-14): agy Gemini OK; GPT 5h ≥ 90%, weekly ~55%. Proceed.
Kit I = C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\ ; outer = its parent.
Source reports (read fully first): C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\run-p2-product\attempt-1\result.json, run-p2-team\attempt-1\result.json, run-p2-reuse\attempt-1\result.json (field finalMessage). Installed project skills: C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\.

## Step 0
Full copy of the kit to C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_K1\auto_rag_v6_4_agent_kit before any edit.

## Deliverables
1. NEW I\docs\REUSE_MAP.md — the reuse map table (component | pinned choice + version + licence + offline/no-admin | reuse type | risk), the "must be written" list (6 components) with reason, licence traps, and these PM decisions (D-REUSE-01..05, 2026-12-14): (01) SQL driver pymssql default (no admin), pyodbc only if IT pre-installed MS ODBC 17/18; (02) all weights/models (fastembed+bge-m3, docling/rapidocr, GGUF) staged once with SHA-256 + licence, runtime HF_HUB_OFFLINE=1, zero-egress test; (03) FTS5 first, LanceDB 0.42.1 only after G0 Windows/ACL/delete/crash check; (04) llama.cpp llama-server on 127.0.0.1 (user-started LM Studio allowed), JSON-schema/GBNF; (05) python-build-standalone + FastAPI/Jinja2/local htmx loopback UI; refresh = per-user Windows Task Scheduler + in-app APScheduler; always-on host deferred to P4 company stage. Rule: every work order starts from REUSE_MAP; new code only as glue or for the 6 listed components.
2. NEW I\docs\PRODUCT_GAPS_2026-12-14.md — product review findings ranked (B1–B3, M1–M11, N1) with the file:line evidence and fix proposals, marked "to resolve in design work order WO-K2 before G1".
3. AI team fixes:
   - NEW I\docs\AI_TEAM_ROLE_SHEET.md — the role sheet (role | responsibility | gates | inputs | outputs | skills incl. installed | model from ladder) + the 2-tier process (Tier-S 5 contexts for small/use-case tasks, citing REVIEW_PROTOCOL.md:24 and check_review_record.py:15/:67; Tier-F full Q28 for data/ACL/deps/offline/UI/gate exits) + human-only gates (G8 usability, G10 pilot acceptance).
   - V6_2_GATES_G0_G10.md: add one accountable owner role per gate (existing profile names only) and replace the 5 non-existent role names with real profiles; mark auditor/challenger/area-manager presence consistent with check_review_record.py:12.
   - .claude/agents/senior-rag-auditor.md: mark DEPRECATED/merged into independent-auditor; remove/strike the LAN/public-web allowance (P1).
   - V6_SKILL_INVOCATION_MATRIX.md: add the 8 installed skills to the roles/gates that use them; add diagnosis-engine row (G4 diagnosis) or mark it later-gate.
4. Upgrade the 9 thin kit skills (I\.claude\skills\{prd-guardian,plugin-security,test-golden,config-first,local-llm-ops,sqlserver-readonly,domain-pack-contract,diagnosis-engine,non-tech-ux}\SKILL.md) with the concrete steps listed in the team report section "STUB UPGRADES" + reference the matching installed skill by name; fix local-llm-ops stale "bundled llama.cpp" line per D-REUSE-04/Q26a. Keep frontmatter valid; each stays focused (≤ ~60 lines).
5. CONTEXT.md (outer + inner): add a dated "State 2026-12-14" section summarising Batch A, B1, B2a (3 WFM plugins, 81 tests), the 8 installed skills, phase-2 reviews and the new docs above.
6. OPEN_ITEMS.md: add pointers to PRODUCT_GAPS, REUSE_MAP, and the minor "backlog_flow.py:81 absolute tolerance 1e-9 undocumented".

## Do Not Touch
Product/fixture code, plugins, tests, config, databases, goldens, MANIFEST.sha256/ZIP/INDEX. Never run build_golden.py, run_core_harness.py, build_v64_bundle.py (any mode). No installs/network. Do not commit. Delete any __pycache__.

## Gates (from I, python -B)
unittest discover (81 OK); tools/check_review_record.py examples/review-record-example.json (same result as before); every edited SKILL.md has valid YAML frontmatter (name, description); diff vs backup lists only the files above.

## Report (compact)
VERDICT: pass | fail
FILES CHANGED/NEW: list
CHECKS RUN: n/total with outputs
DEVIATIONS: file:line or none
NEXT ACTION: one line
