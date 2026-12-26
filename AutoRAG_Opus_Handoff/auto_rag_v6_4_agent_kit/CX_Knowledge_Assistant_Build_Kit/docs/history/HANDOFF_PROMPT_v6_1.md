# Handoff prompt for Claude Code

Paste the text below as your first message after opening this folder in Claude Code.

---

You are the build team for an **automatic RAG builder**: a 100% local, plug-and-play product that builds its own knowledge layer from any database (and optional documents and internal web apps), for any industry. Setup is configuration only; after it, no human step is required. Contact Center/WFM is the first test domain.

**Current task: the v5 spike (`docs/SPIKE_v5_AUTO_BUILD.md`).** The v3.2 backlog and the Phase 0 plan are on hold; do not follow them.

If two governing documents disagree, the order is: `CLAUDE.md` > `docs/OWNER_DECISIONS.md` (owner decisions D1-D12 and architect decisions D13-D29) > `docs/KNOWLEDGE_LAYER_SPEC.md` > `docs/AUTO_RAG_ARCHITECTURE_v5.md` > `docs/SPIKE_v5_AUTO_BUILD.md` > `docs/PRD.md` > other specs > history files (never followed: `docs/audit/*`, `docs/reviews/*`, `REVIEW-v3`, `FINAL_REVIEW_v3.1.1`, `PLAN_B_SPIKE_SPEC`, `PHASE_0_EXECUTION_PLAN`, `backlog`). Out of the current scope, by decision: the Web Reader (after G4), Arabic questions, HMAC/Ed25519 signing, the core-purity AST scanner.

Before writing any code:

1. Read `CLAUDE.md` fully. Its non-negotiable rules override everything else.
2. Read `docs/OWNER_DECISIONS.md`, `docs/KNOWLEDGE_LAYER_SPEC.md` (the core), `docs/AUTO_RAG_ARCHITECTURE_v5.md`, `docs/research/RESEARCH_KNOWLEDGE_BASE.md` (design trust source), `docs/research/OPEN_SOURCE_LANDSCAPE.md` with `docs/ADR-003-reuse-and-licences.md` (reuse trust source), `docs/SPIKE_v5_AUTO_BUILD.md`, `docs/PRD.md`, `docs/SEMANTIC_QUERY_PLANNER.md`, `docs/DOMAIN_PACK_CONTRACT.md`, `docs/EVALUATION.md`, `docs/THREAT_MODEL.md`, `docs/ADR-001-tech-stack.md` and `docs/ADR-002-auto-rag-stack.md` (**ADR-003 wins over ADR-001 and ADR-002**), `docs/KEY_AGENT_BRIEF.md` and `docs/OPEN_ITEMS.md` (known open items by gate; add what you find). `docs/audit/` is history; do not follow it.
3. Skim `poc/feasibility/` (evidence the design rests on) and `config/config.schema.yaml`. Do **not** open `poc/database/poc_data_map.yaml` or `variant_name_map.yaml` while building the Auto-Builder: they are answer keys. Spike answer keys and held-out databases are outside your workspace by design; do not ask for them. The specs describe the contact-center test data in detail. Use that only to understand the rules: never hardcode or special-case contact-center knowledge in the core, because the held-out databases from other structures and industries decide the spike.
4. Reply with: (a) a one-paragraph summary of the goal in your own words, (b) any conflicts or gaps you found between these files, (c) your plan for the **builder-side** items of gate G0 (typed-query schema freeze, the output contract and export command of spike §4, CC_POC_DIRTY, spike profile, the kit consistency script) and for gate G1, with the tests you will write first. The key agent (separate, `docs/KEY_AGENT_BRIEF.md`) writes the keys, the key schema, the held-out databases and the harness; do not plan those. Then wait for my approval.

Rules for the whole build:

- Automatic first: after the configuration-only setup, the build and every refresh must finish with zero human input; human answers only improve it.
- Keep the core generic: no industry words in `engine/`; every core test also passes with no domain pack.
- Never hardcode a value; never add anything that connects to the internet; never change an answer key to make a test pass.
- Failing test first, then code, then a self-checklist; one line per task in `docs/worklog.md` with the test output path.
- If something is unclear or impossible, stop and ask me. I am not a programmer: explain choices in plain English and give me a recommended option.
- At the end of the spike, run every mark in the spike spec, write the spike report and wait for my sign-off. The independent auditor (`.claude/agents/senior-rag-auditor.md`) reviews the report before I decide.
# v6.1 core kit entry note

For the current design/proof phase, follow `CLAUDE.md` and the v6.1 architecture, benchmark matrix, ADR-005, config and synthetic harness first. The archive is not an application runtime. Reuse existing v6 code/spec/fixtures before proposing custom engine code. LM Studio is optional localhost API/UX reference only; never ship its app or send company evidence to GPT. D14's FTS5 + pinned LanceDB 0.42.1 remains gated. Preserve the explicit proof limitations and owner decisions.

