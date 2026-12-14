WORKER RULES: no skills (other than reading the SKILL.md files named below), no ~/.claude, no relays or other models.

# WORK ORDER K2: core design contracts (docs only). Tier-F. The committee voted unanimously to approve: A Gemini Neon, B GPT Sol, C Claude Sonnet.
Frozen scope (binding, read it fully first): C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-K2-scope.md, SHA-256 9b04a853f5145323f1520ec5a7481b559aedd1822005dc6a26d61ff180270c39. Where rewritten lines conflict with older quoted amendment text, the rewritten lines win, as do the v3/v4 amendments.
Kit root: C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\ (I = CX_Knowledge_Assistant_Build_Kit\). Contracts go under I\docs\contracts\.

## Steps
0. Backup first: copy the kit folder to C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_K2 (git also tracks it).
1. Read every SKILL.md the scope names: kit skills in I\.claude\skills\<name>\ and installed skills in C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\<name>\. Apply them. Do NOT use cc-wfm-domain for core contracts.
2. Write deliverables 1–8 exactly as the scope defines them: SEMANTIC, ACCESS, PUBLICATION, ENFORCEMENT, TRACEABILITY, OFFLINE_RUNTIME and CHECKS, plus the OPEN_ITEMS/CONTEXT updates.
   - Reuse first: cite REUSE_MAP.md §1 components. Specify our own logic only for the 6 must-write components.
   - Cite kit sources by path; they must be ALLOWED, or RESTRICTED with the condition met. Never cite HISTORICAL files.
   - The test vectors need hand or reference-SQL expected values, two non-WFM domains, the 5/5/3 minimums (ENFORCEMENT 3/3/2), and category tags.
   - Write plain user-facing messages.
   - OPEN_ITEMS gets an "OWNER DECISIONS REQUIRED" section.
   - Panel C minor findings to apply:
     - (a) Add deliverable 8 as an explicit item.
     - (b) In the egress rule, the approved SQL host is the configured read-only data source, not an external API; cite its config key.
3. Run every CHECKS.md command yourself (read-only checks only). Paste the output. Fix the contracts until all checks pass. Never run build_golden.py, run_core_harness.py or build_v64_bundle.py; any check of the bundle uses `--check` only.
4. Also run the existing gates and confirm nothing broke, from I:
   - `python -m unittest discover -s tests` (expect 81 OK).
   - The check_agent_skills command used in K1.
5. Commit locally as checkpoint "K2-contracts". The commit message ends with: Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

## Report
- VERDICT.
- Files created or changed, with line counts.
- SKILLS APPLIED: each skill, followed by the steps used.
- CHECKS.md output (summary plus any failure).
- Gate output.
- Every B/M/N item mapped to its contract section and test IDs (a short table).
- Owner decisions listed.
- Commit hash.
- Anything unknown.
