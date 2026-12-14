WORKER RULES: no skills, no ~/.claude, no relays or other models. DO NOT EDIT ANY FILE. Do not install anything.

# TASK: Validate a third-party recommendation of RAG apps and Claude Code skills, against (a) public sources and (b) what the Auto-RAG kit and the owner's setup already have. Decide which skills are worth adding for BUILDING the app.

## The recommendation to validate (written by another model; treat as claims to check, not facts)
Similar apps: Marker-Inc-Korea/AutoRAG (tests RAG module combos, exports YAML; sample uses OpenAI), RAGFlow (~73k stars, local via Ollama/Xinference), Kotaemon (Ollama, llama-cpp-python, GraphRAG), AnythingLLM / Open WebUI / PrivateGPT (claim: AnythingLLM lowest hallucination 6% on a 5,047-page corpus per promptquorum), reference Ollama + bge-m3 + SQLite vector store.
Skills: obra/superpowers; mattpocock/skills (claims ~281k stars; improve-codebase-architecture, grill-me); GitHub Spec Kit (claims 106k+ stars); Anthropic official plugins code-review, feature-dev, security-guidance; awesome-skills/code-review-skill (2.4k stars); sickn33 senior-architect (architect-review rated 13% by tessl); Jeffallan rag-architect (Snyk advised review); popey rag-engineer.
Starter stack suggested: Spec Kit or grill-me → Superpowers → code-review, rag-architect as reference; 20–30 own-document questions to test retrieval first.

## Already available (do not recommend duplicates)
Owner's Claude Code already has installed: superpowers (brainstorming, writing-plans, TDD, systematic-debugging, code review request/receive, verification), mattpocock-skills (grilling, tdd, codebase-design, domain-modeling, diagnosing-bugs, prototype, research, code-review, writing-for-agents), built-in code-review, security-review, simplify, engineering plugin (architecture ADR, system-design, testing-strategy, tech-debt, code-review), data plugin.
The Auto-RAG kit itself ships 23 project skills + 13 agent roles: read the list in C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\.claude\skills\ (e.g. rag-pipeline, evaluation, test-golden, semantic-layer, knowledge-lifecycle, local-llm-ops, security-baseline, plugin-security, generic-core-boundary, core-reuse-benchmark, work-protocol, audit-checklist, prd-guardian ...) and .claude\agents\.
Owner rules: product runtime 100% offline, no external APIs; build-time research allowed; every skill must be read before install (skills can run code); work goes through a multi-model delegation flow (no single-model self-review).

## Do
1. Check each claim you can with web sources (star counts, licences, local-model support, last activity, security notes). Mark VERIFIED / WRONG / UNVERIFIABLE with the URL.
2. For each recommended skill: ALREADY HAVE / DUPLICATES KIT SKILL <name> / ADDS VALUE (what gap) / AVOID (why).
3. Apps: which are worth studying as reference designs for the kit's architecture (local connector + per-company knowledge layer + read-only DBs + scheduled refresh) — and which conflict with P1 offline or the kit's design.
4. Final recommendation: at most 3 skills worth adding (or none), each with the gap it fills, risk, and where it fits in the kit's Q28 team process.

## Report Contract (SHORT)
VERDICT: <one line>
TABLE: item | claim check | vs existing | recommend (add/skip/study/avoid) | evidence URL or kit file
TOP PICKS (max 3): - name — gap — risk
NEXT ACTION: one line
