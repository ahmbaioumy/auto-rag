WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: K1 fix round 1 — answer each audit finding (fixed with change, or disagree with file:line evidence). Same rules as K1: docs/skills only, no code/config/tests/DB, do not commit, delete __pycache__, keep _backup_before_K1 untouched.

Auditor GPT Sol findings + PM rulings:
F1 [major] AI_TEAM_ROLE_SHEET.md:35 Tier-S conflicts with binding governance (OWNER_DECISIONS.md:27–29, V6_2_REVIEW_PROTOCOL.md:12–14, check_review_record.py:12,242). PM ruling: mark Tier-S as "PROPOSED — inactive until owner approval; until then the full Q28 sequence applies" and state that a checker change would be required.
F2 [major] V6_2_GATES_G0_G10.md:17 G10 owner "owner" is not a profile. PM ruling: accountable coordinator = area-manager; keep a separate line "human acceptance: product owner (not an agent)".
F3 [major] domain-pack-contract/SKILL.md:13–16 omits core-version compatibility, formula allowlist, active-variant existence, glossary references, RETAIL_MIN end-to-end (DOMAIN_PACK_CONTRACT.md:111–116) and the minimal-pack CI command. Add them; if no runnable command exists yet, write "command: not implemented yet (later gate)" — never invent one.
F4 [major] test-golden/SKILL.md:17 variant-parity runner is not real. Label variant parity "not implemented yet" with what must exist; keep only real commands.
F5 [major] diagnosis-engine/SKILL.md:16 dropped safety limits. Restore poor-fit ranking-only rule and queueing exclusions from DIAGNOSTIC_VALIDATION.md:83–85.
F6 [major] REUSE_MAP.md:59 vs V6_2_GATES_G0_G10.md:23 conflict. PM ruling: G0 only inventories LanceDB wheel availability/licence on the target PC; the ACL/delete/crash checks move to the G6 entry gate (FTS5 used until then). Update REUSE_MAP D-REUSE-03 wording accordingly.
F7 [minor] OPEN_ITEMS.md:85 still requires senior-rag-auditor → point to independent-auditor.
Plus (PM addition): add two new files I\docs\KIT_FILE_MAP.md and I\docs\KIT_USAGE_POLICY.md copied verbatim from C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\KIT_FILE_MAP.md and KIT_USAGE_POLICY.md, and add one line to both CONTEXT.md files and 00_OPUS_HANDOFF-independent docs pointer (CONTEXT only) saying every work order must follow KIT_USAGE_POLICY.md and REUSE_MAP.md.

Gates (from I): python -B -m unittest discover -s tests (81 OK); python -B tools/check_agent_skills.py OK; diff vs _backup_before_K1 shows only K1 files + the 2 new docs.

Report: F1..F7 + addition → fixed|disagree + evidence; CHECKS; NEXT ACTION.
