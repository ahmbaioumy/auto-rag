WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Result challenge of the finished WO-B2a build. READ-ONLY: edit nothing in the kit or backup; python -B; probes with timeouts ≤ 20 s; delete any __pycache__ you create.

Usage gate reading (PM, 2026-12-14): GPT 5h remaining ≥ 90%, weekly 60%; agy Gemini OK. Proceed.

Context: scope C:\Users\lenovo\AppData\Local\Temp\claude\s\104844322974\scratchpad\read\WO-B2a-scope.md (v4, sha 4fdbe876…), handoff WO-B2a-handoff.md, audit brief brief-B2a-audit.md, re-audit brief brief-B2a-reaudit.md (same folder). Kit I = C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\. Two auditors (GPT Sol, Claude Sonnet) now PASS after one fix round: gates OK, vectors recomputed independently, mutation tests killed, overflow probes refused.

## Your job: find the assumption that makes this wrong
Do not repeat the audits. Attack what they may have missed, for example:
1. Maths meaning: is the workload-weighted timing_residual the right reading for "intraday mismatch"? Can it be large when staffing is fine or ~0 when hours are badly misallocated (construct a counter-example)? Do P1–P4 "largest material driver" results depend on the materiality value passed in?
2. Erlang C: correctness near N = A+1, tiny volumes, threshold extremes, rounding of agents, consistency of required_agents vs evaluate at the returned N (does evaluate(N) meet target and evaluate(N-1) miss it?).
3. Backlog demand/capacity effects: does the formula match SPEC.md:26-28 / DIAGNOSTIC_VALIDATION P5 intent, and does identity_ok catch real data errors (missing day, reordered days)?
4. Will these primitives actually serve RC1–RC5 (poc/golden/golden_questions.csv:24-28) and a non-WFM future pack (P2 domain-agnostic)? Anything here that leaks WFM into core or blocks reuse?
5. Honesty: any claim in SPEC.md addendum, OPEN_ITEMS notes or test names that overstates what is proven?

## Report (compact)
VERDICT: accept | accept_with_followups | reject
FINDINGS (all blockers/majors; useful minors) — evidence: file:line | command output | counter-example numbers
NEXT ACTION: one line
