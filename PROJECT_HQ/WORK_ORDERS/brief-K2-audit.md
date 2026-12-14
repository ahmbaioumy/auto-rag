WORKER RULES: no skills, no ~/.claude edits, no relays or other models. AUDITOR, read-only: edit nothing, commit nothing. NO RUNNING: read-only file viewing commands are allowed (Get-Content, cat, grep, Select-String, ls, git show/diff/log). Do not run tests, scripts or probes; list any needed runs under RUN REQUESTS.
Usage gate reading (PM, 2026-12-14): GPT 5-hour remaining 42%, weekly remaining 51%. Proceed.

# AUDIT: K2 core design contracts (Tier-F, docs only). Commit 472be51 "K2-contracts" in C:\Users\lenovo\Desktop\Auto_RAG. See the diff with `git show 472be51`.
- Binding scope: C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-K2-scope.md (sha 9b04a853…, unanimously approved).
- Worker report: ...\scratchpad\read\K2-worker-report.md.
- Independent validator report: ...\scratchpad\read\K2-validator-report.md. All CHECKS passed: 66 vectors, gaps 15/15, 81 tests OK, clean tree.
- Sources: kit I\docs\PRODUCT_GAPS_2026-12-14.md, REUSE_MAP.md, OWNER_DECISIONS.md, KIT_USAGE_POLICY.md, KIT_FILE_MAP.md, and the skills named in the scope.

Judge the CONTENT; mechanical checks already passed. For each contract:
- Does it really close each gap B1–B3, M1–M11 and N1 as the scope demands, or only name it?
- Are the rules precise enough for a builder to implement without guessing?
- Are expected values in test vectors correct? Recompute a sample by hand.
- Is it reuse-first, citing REUSE_MAP §1, with own logic only in the 6 must-write components?
- Is it offline-safe (P1), domain-agnostic (P2), per-source scheduled refresh (P3), and staged rollout (P4)?
- Is security sound: ACL before every retrieval, cache, LLM context and export path; revocation; last admin; egress including child processes; secrets failing closed?
- Do the plain user-facing messages exist?
- Is the OWNER DECISIONS list honest, with no hidden owner decisions taken by default?
- Are there contradictions between contracts or with the kit?

Report: VERDICT pass|fail; FINDINGS [blocker|major|minor], each with file:line evidence and the correct fix; RUN REQUESTS (if any); NEXT ACTION.
