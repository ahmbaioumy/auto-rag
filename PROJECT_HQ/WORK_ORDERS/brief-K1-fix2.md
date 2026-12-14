WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: K1 follow-up — record the owner's approval of the Tier-S review path (docs only; same rules as K1).

Owner decision (owner, in chat, 2026-12-14): "Approve" the lighter review path: small/use-case tasks run 5 AI steps (2-reviewer panel → one worker → validator → combined auditor+challenger (different family) → PM-last); big/risky work (data, ACL/security, dependencies, offline, UI, gate exits) keeps the full Q28 chain.
1. docs/OWNER_DECISIONS.md: add a new binding row OWN-09 (2026-12-14) with that text; note it narrows Q28 for Tier-S only.
2. docs/AI_TEAM_ROLE_SHEET.md: change Tier-S from PROPOSED to ACTIVE per OWN-09; keep the rule that tools/check_review_record.py does not yet support the Tier-S sequence — until a later work order updates the checker, Tier-S records are checked manually by the PM (state this plainly).
3. docs/OPEN_ITEMS.md: add item "Update tools/check_review_record.py to accept the OWN-09 Tier-S sequence (code work order)".
Gates: unittest (81 OK), check_agent_skills OK. Report: changes with file:line, CHECKS, NEXT ACTION.
