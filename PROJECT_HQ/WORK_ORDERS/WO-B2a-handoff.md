# WO-B2a — PM handoff authorization (Q28)

- Work order: WO-B2a (3 contact_center_wfm plugins)
- Frozen scope: scratchpad\read\WO-B2a-scope.md v4, SHA-256 4fdbe876f9655254efb4f60fdf7e0b7475d5e287cd20465c8bd703e7581e3d2c
- Prework committee (2 separate contexts, low-risk justification in scope): 
  - Panel A (technical/reuse) — agy gemini-4-neon-medium — run-B2a-panelA-v4 — VERDICT approve, hash quoted 4fdbe876…
  - Panel B (security/offline + client-proxy + end-user-advocate input, simulated) — agy gemini-4-neon-medium — run-B2a-panelB-v4 — VERDICT approve, hash quoted 4fdbe876…
  - Unanimous on the same hash. Earlier versions v1–v3 superseded.
- PM: main Opus session (claude-opus-5-5), not a voter.
- Authorized worker (one, named): agy gemini-4-hydrogen-medium via launcher role=worker (ladder fallback per owner's CLAUDE.md if limited; any fallback model must be recorded in the review record).
- Decision: AUTHORIZED 2026-12-14, PM Opus. Owner override on record: B2 before G0 ("B2 anyway", 2026-12-14).
- Non-binding implementation notes from the approving votes (do not change scope): A>500 must COMPUTE without overflow (DV-05 bounds only runaway loops); DV-02 = threshold 0, DV-03 = N<=A; SPEC.md append also documents sla_impact_note, warning, and analyse baseline-length handling; AST scan covers ast.Import AND ast.ImportFrom plus forbidden builtin calls.
