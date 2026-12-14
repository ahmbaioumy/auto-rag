WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Read EVERY file of the Auto-RAG v6.4 kit in full (read-only) and return one complete, evidence-backed briefing for the project manager.

## Usage reading (for the kit's mandatory usage gate)
Fresh reading taken by the manager just before dispatch (2026-12-14): Codex 5-hour window 43% remaining, weekly window 65% remaining. This satisfies the gate; do not stop on it.

## Allowed File Scope (READ ONLY):
- C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\ (everything inside, including auto_rag_v6_4_agent_kit\ and 00_OPUS_HANDOFF.md)

## Do Not Touch:
- Do NOT edit, create, move or delete ANY file. Do not run builds, tests, installers, pip, or network calls.
- Read-only commands allowed: listing files, reading files, `python build_v64_bundle.py --check` only if needed to confirm file list.
- Do not commit. Do not rebuild or re-extract the ZIP.

## Method
1. List every file (expect ~230). Read each one IN FULL, not just headers. Binary files: note name/size only.
2. Keep a coverage ledger: every file path + "read fully" / "partial (why)" / "binary".
3. Follow 00_OPUS_HANDOFF.md required-reading order and note the instruction precedence it defines.

## What the briefing must cover (cite file:line for every claim)
A. Purpose and architecture: what Auto-RAG is, components, data flow (local model, per-company knowledge layer, read-only DB/file connectors), credential isolation.
B. Gates G0–G10: what each gate requires, its tests and evidence; exactly what G0 covers and its exit criteria.
C. Binding owner decisions already in the kit (Q-numbers, e.g. Q04, Q07, Q26b, Q28) with their exact wording.
D. Review/prework protocol: reviewer roles, separation rules, PM handoff, what counts as evidence.
E. What actually exists as code/tests/data today vs. only planned. Run nothing; judge by reading.
F. Domain packs: WFM pack contents, retail/supermarket content, how the core stays domain-agnostic.
G. Scheduled refresh: everything the kit says (per-source schedule, watermark, run status, stale/fail-closed behavior).
H. Offline/zero-install/security/license: what the kit requires and where it allows network (LAN, web import, etc.).
I. Check against these four owner principles and mark each MATCH / CONFLICT / MISSING with evidence:
   P1 100% offline, no external APIs. P2 domain-agnostic builder (supermarket as well as WFM).
   P3 scheduled per-source knowledge refresh is critical. P4 rollout WFM team -> contact center -> company.
J. Contradictions, gaps, missing files referenced but absent, config drift, risks. Severity blocker/major/minor.
K. Open questions the owner must decide before G0 (only real owner decisions, not engineering choices), each with the evidence that makes it necessary.

## Acceptance Criteria:
1. Coverage ledger lists every file; any file not read fully is named with the reason.
2. Every claim in A–K has a file:line citation; no claim without one.
3. No file changed (manager checks file list/timestamps before and after).

## Report Contract:
Return the full briefing as your final message, in this order:
VERDICT: pass | fail (fail = could not read everything)
COVERAGE: <files read fully>/<total>, plus list of partial/binary files
SECTIONS A–K (bullets, each with file:line)
FINDINGS (all blockers and majors): - [blocker|major|minor] <finding> — evidence: <file:line>
OWNER QUESTIONS (K)
NEXT ACTION: <one line>
