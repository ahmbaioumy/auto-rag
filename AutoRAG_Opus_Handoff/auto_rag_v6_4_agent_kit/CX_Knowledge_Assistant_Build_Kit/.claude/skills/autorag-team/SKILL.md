---
name: autorag-team
description: Manually run the v6.4 build-time team gates and evidence records.
disable-model-invocation: true
---
# Auto-RAG build-time team workflow

Invoke explicitly only when the owner requests this workflow. This skill is for build organization, never product runtime.

1. Read `CLAUDE.md`, `docs/OWNER_DECISIONS.md`, `docs/V6_2_TEAM_PLAYBOOK.md`, `docs/V6_3_START_HERE.md` (active v6.4 G0-G10 entrypoint), `docs/V6_2_GATES_G0_G10.md`, `docs/V6_2_REVIEW_PROTOCOL.md`, the applicable existing skill and module row.
2. Write a bounded work order with user need/value/no-value criteria, local reuse search, public ready-code research (if authorized), security/offline/dependency review, tests, paths and SHA-256 scope.
3. Obtain 2–4 distinct reviewer contexts, including technical/reuse and value; include security/offline when relevant. Require explicit unanimous yes on exact hash. Do not mimic multiple reviewers in this context. Dissent or unavailable independence means no worker authorization.
   Before any worker, run `python tools/check_review_record.py --preflight <prework-record.json>`. `PREFLIGHT_COMPLETE_NOT_AUTHORIZED` is a structural completeness result only; it never authorizes implementation.
4. Main Opus is PM/orchestrator. Authorize one worker only after the review; never spawn nested agents. Run validation in a clean copy, then read-only auditor, independent challenger, clearly simulated client proxy, area manager and PM last.
5. Record outcomes with `docs/V6_3_REVIEW_RECORD_SCHEMA.json`. The v6.3 handoff step is mandatory between preflight and any worker: after preflight the PM records the explicit worker authorization, then run `python tools/check_review_record.py examples/handoff-record-example.json --handoff`. Run `python tools/check_review_record.py examples/preflight-record-example.json --preflight` and `python tools/check_review_record.py examples/review-record-example.json` as illustrations only. The final sequence includes `end_user_advocate` after `client_proxy`. The checker is structural, not approval.
6. Follow G0–G10 without fixed dates. Never claim simulated acceptance as real user evidence, product behavior as proven without tests, or online/runtime actions as performed.
