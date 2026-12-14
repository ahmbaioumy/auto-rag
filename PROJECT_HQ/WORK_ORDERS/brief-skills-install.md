WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Install 8 owner-approved Claude Code skills at PROJECT level for Auto-RAG, pinned and verified.

Target folder: C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills\<skill-name>\ (create if missing). Do NOT touch ~/.claude, the kit folder AutoRAG_Opus_Handoff, or any backup.
Download area (untrusted, separate): C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\skills-dl\ — clone/download there only; never run any script from the downloads.

## Skills (owner approved 2026-12-14)
1 differential-review — https://github.com/trailofbits/skills — plugins/differential-review/skills/differential-review/
2 spec-to-code-compliance — https://github.com/trailofbits/skills — plugins/spec-to-code-compliance/skills/spec-to-code-compliance/
3 property-based-testing — https://github.com/trailofbits/skills — plugins/property-based-testing/skills/property-based-testing/
4 python-testing-patterns — https://github.com/wshobson/agents — plugins/python-development/skills/python-testing-patterns/
5 python-background-jobs — https://github.com/wshobson/agents — plugins/python-development/skills/python-background-jobs/
6 llm-evaluation — https://github.com/wshobson/agents — plugins/llm-application-dev/skills/llm-evaluation/
7 hybrid-search-implementation — https://github.com/wshobson/agents — plugins/llm-application-dev/skills/hybrid-search-implementation/
8 webapp-testing — https://github.com/anthropics/skills — skills/webapp-testing/ (includes scripts/with_server.py)

## Steps
1. `git clone --depth 1` each repo (3 repos) into the download area; record each HEAD commit SHA.
2. Copy ONLY the listed skill folder contents (SKILL.md plus its own references/scripts files) into the target folder. Never copy hooks/, hooks.json, settings, .claude-plugin, or anything outside the skill folder.
3. Add to each installed skill folder: SOURCE.txt (repo URL, path, commit SHA, date, license name) and the repo's LICENSE file copy.
4. Verify each installed skill: SKILL.md has valid frontmatter name/description; list every file with size; grep all installed files for network/exec risk (curl, wget, requests, urllib, http://, https:// calls in code, subprocess, os.system, pip install) and report each hit with file:line and whether it is code or just prose/examples. For webapp-testing/scripts/with_server.py confirm stdlib-only, localhost-only.
5. Delete the download area when done.

## Report (compact)
VERDICT: pass | fail
INSTALLED: name | commit SHA | files | license
RISK HITS: file:line | code or prose | assessment
NEXT ACTION: one line
