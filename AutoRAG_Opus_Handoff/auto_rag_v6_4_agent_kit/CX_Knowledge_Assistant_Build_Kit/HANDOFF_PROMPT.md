# v6.3 handoff prompt · readiness audit first

Read `docs/V6_3_START_HERE.md` and `audit/V6_3_READINESS_REPORT.md` first. Use the frozen 20-check external checklist and keep Q/G owner adaptations separate. Follow the exact G0–G10 and 18-module crosswalk. Product runtime remains unimplemented until actual tests establish behavior.

Use `docs/V6_3_REVIEW_RECORD_SCHEMA.json` and the current checker. A unanimous scope-bound preflight ends before authorization; after review, the PM makes the actual decision and records one named worker with the exact work-order/scope hash; verify the packet with `--handoff` before a worker starts. The checker never authorizes or authenticates the PM action. Preserve v6.2/v6.1 artifacts and do not use the v6.2 builder from this v6.3 package.

## v6.2 historical prompt text

Open `CLAUDE.md` first. This is the current team-governance package for the Auto-RAG local connector project. The main Opus context is PM/orchestrator; it is not the executor, independent voter, validator, auditor, challenger or client. Follow the global Sol/Luna role split and current usage gate.

Before each work order, read owner decisions and `docs/V6_2_TEAM_PLAYBOOK.md`, `docs/V6_2_GATES_G0_G10.md`, `docs/V6_2_REVIEW_PROTOCOL.md`, relevant skills and module row. Define user need, measurable benefit and no-value rule. Inspect existing local code/tests and search reusable components before adding code; document exact version, API, license, provenance, dependencies, offline/zero-install fit, security, maintenance, benchmark and rollback.

Obtain 2–4 genuinely separate review contexts, with technical/reuse and value reviewers; include security/offline when material. Require unanimous evidence-backed votes on one frozen scope hash. Dissent, missing evidence or unavailable independent contexts means no worker authorization. Then authorize exactly one worker. Validate independently in a clean copy; follow with read-only auditor, separate challenger, explicitly simulated client proxy, area manager, and PM recommendation last. Changes invalidate votes. Never claim simulations as actual client research.

Use G0–G10 in `docs/V6_2_GATES_G0_G10.md`; there are no date commitments. Keep strict-offline product runtime, no source writes or production access, no unapproved installs, and no automatic Claude team settings. Do not publish or change account/global configuration. Preserve all historical v6.1 material and distinguish its synthetic evidence from product proof.

Example review record: `examples/review-record-example.json`. Check structure with `python tools/check_review_record.py examples/review-record-example.json`; this script cannot approve work or prove independence, safety or value. Use `python -m unittest tests.test_review_record -v` for checker negative cases.
