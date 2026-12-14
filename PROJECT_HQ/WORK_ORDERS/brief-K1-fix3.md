WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: K1 tiny fix (docs only, same rules).
1. docs/V6_2_GATES_G0_G10.md:21 and inner CONTEXT.md:20 (and any other kit text still calling Tier-S proposed/inactive — grep "Tier-S") → say "ACTIVE per OWN-09 (owner 2026-12-14); PM checks Tier-S records manually until the checker supports it".
2. docs/KIT_FILE_MAP.md:3 → note "237 files mapped as of 2026-12-14 before this map and KIT_USAGE_POLICY.md were added; kit now has 239" and add 2 rows for KIT_FILE_MAP.md and KIT_USAGE_POLICY.md (BUILD-RULE, ALLOWED).
Then run from I: python -B -m unittest discover -s tests ; python -B tools/check_agent_skills.py ; grep -rn "Tier-S" docs CONTEXT.md ../CONTEXT.md. Report the 3 outputs verbatim (short).
