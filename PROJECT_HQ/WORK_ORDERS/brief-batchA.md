WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Batch A — fix documentation, skill, config and checker drift in the Auto-RAG v6.4 kit (owner-approved fixes from the 2026-12-14 two-reviewer stamp). No product code.

Kit: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\  (K = auto_rag_v6_4_agent_kit\, I = K\CX_Knowledge_Assistant_Build_Kit\)
Evidence: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\stamp-astra.md, stamp-sonnet.md, owner-decisions.md, crosscheck.md

## STEP 0 (mandatory, before any edit)
Copy the whole folder K to C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_batchA\auto_rag_v6_4_agent_kit\ (byte copy). Do not edit the backup.

## Allowed File Scope (edit only these; minimal, surgical edits; keep history — mark superseded text, do not delete decision history)
1. Owner decisions/docs: I\docs\OWNER_DECISIONS.md, I\docs\OPEN_ITEMS.md, I\docs\V6_CONTRADICTION_AND_GAP_REGISTER.md, I\docs\PRD.md, I\docs\SPIKE_v5_AUTO_BUILD.md, I\docs\V6_2_GATES_G0_G10.md, I\docs\V6_3_START_HERE.md, I\CLAUDE.md
2. Skills: I\.claude\skills\autorag-team\SKILL.md, knowledge-lifecycle\SKILL.md, prd-guardian\SKILL.md, security-baseline\SKILL.md
3. Config: I\config\default.yaml, I\config\config.schema.yaml, I\config\v6-defaults.json, I\config\v6_1-core-defaults.json
4. Checker: I\tools\check_review_record.py, plus I\tests\test_review_record.py and I\examples\*.json ONLY if needed to keep tests passing.

## Fixes
A1 OWNER_DECISIONS.md: add a dated addendum "Owner principles 2026-12-14" (verbatim meaning): P1 100% offline at runtime, no external APIs — supersedes the runtime network allowances (private-LAN model D22, one-shot public import Q04, external GPT comparison Q16/OWN-05); staging downloads by a human outside runtime stay allowed (ADR-005:11). P2 domain-agnostic builder; WFM is only the first use case. P3 scheduled per-source refresh is critical. P4 rollout stages: (1) WFM team pilot, (2) contact center, (3) whole company — each stage is a gate with named pilot users and exit criteria TBD. Hardware: G0 runs on the dev PC first, then the owner's low-spec PC, high-spec PC requested later; D22 "Mac mini 64 GB" is an architect assumption, NON-binding (mark it so where stated: SPIKE_v5_AUTO_BUILD.md:195, PRD.md:513). Also fix the stale precedence list (OWNER_DECISIONS.md:22) to rank 00_OPUS_HANDOFF.md / v6.4 docs first, and dedupe the duplicated addendum (:7-18 vs :73-75) by marking one as duplicate.
A2 Stale "owner acceptance still needed" for Q26a/Q26b (OPEN_ITEMS.md:72, V6_CONTRADICTION_AND_GAP_REGISTER.md:20): mark RESOLVED — binding per 00_OPUS_HANDOFF.md:38,40 and ADR-004:3.
A3 PRD.md v5 deployment text (:27,:181,:752 Mac/desktop/no-browser): add a clear "Superseded by ADR-004 (Windows standard-user loopback browser)" note at each spot; do not rewrite the PRD.
A4 I\CLAUDE.md: mark the old v6.2 precedence chain as superseded by K\00_OPUS_HANDOFF.md:40.
A5 Gates: in V6_2_GATES_G0_G10.md and V6_3_START_HERE.md add P4 stage gating note under G10 (pilot) and a note that G0 proposed launch/query/refresh runtime tests depend on later gates (G0 = inventory/research exit).
A6 Skills: autorag-team → reference docs\V6_3_REVIEW_RECORD_SCHEMA.json and the mandatory v6.3 handoff step (examples\handoff-record-example.json) instead of V6_2/preflight-only; knowledge-lifecycle → align with v6.4 refresh rules (per-source schedule, watermark only advances on success, keep last verified generation shown as stale, "latest" = live read, fail closed; cite AutoRAG_Knowledge_Layer_Refresh_Research.md); prd-guardian → route to v6.4 docs/G0–G10 not v5 spike; security-baseline → cache key must include source watermark + ACL epoch (Q26b).
A7 Config reconcile — v6_1-core-defaults.json and binding Q22/Q26a/Q26b win: reranker disabled by default (default.yaml:225 + schema default); model engine default = user-supplied loopback (default.yaml:126 + schema); cache_answers_until_refresh must not bypass Q26b — "latest" questions bypass cache unless watermark + ACL epoch revalidated (default.yaml:143 + schema + v6-defaults.json). Refresh: default mode = scheduled (v6-defaults.json:74); add per-source keys in schema + default.yaml for SQL and document sources: schedule (cron-like or daily_time), max_age, retries, retry_delay, stale_behavior: fail_closed (keep global refresh.daily_time as fallback default). Keep Q04 text but align runtime network defaults to off per A1. Keep JSON valid and YAML parseable.
A8 check_review_record.py: add end-user-advocate to the mandatory sequence per docs\V6_2_REVIEW_PROTOCOL.md:13,18 (it is at check_review_record.py:12). Update tests/examples only as needed.

## Do Not Touch
- Anything outside the allowed scope. NEVER edit K\00_OPUS_HANDOFF.md, the ZIP, INDEX.md, MANIFEST.sha256, *BASELINE*.txt, build_v6*_bundle.py, poc\, domain\, business_formula_library\.
- Do NOT run build_v64_bundle.py in any mode. No pip/installs, no network, no git, no commits.

## Gate Commands (run from I\, report output)
- python -m json.tool config\v6-defaults.json >NUL && python -m json.tool config\v6_1-core-defaults.json >NUL
- python tools\check_review_record.py --help (or its self-test if any) and python -m unittest discover -s tests -p "test_*.py" -v
- python tools\check_agent_skills.py (if it runs without network)
- YAML: if PyYAML is missing, state so and do a careful manual indentation check.

## Acceptance Criteria
1. Backup exists and is complete (file count equals source).
2. Every fix A1–A8 done, each listed with file:line of the change.
3. All gate commands pass, or failures shown with output and explained (pre-existing vs new; compare against the backup by running the same command there).
4. No file outside scope changed (list changed files via a full recursive compare against the backup).
5. Expected side effect noted: MANIFEST.sha256 / ZIP no longer match edited files — do NOT fix; just report.

## Report Contract
VERDICT: pass | fail
CHECKS RUN: <n passed>/<n total>
CHANGES: A1..A8 — file:line — one line each
CHANGED FILES: full list from backup compare
GATE OUTPUT: short
FINDINGS: - [blocker|major|minor] ... — evidence
NEXT ACTION: one line
