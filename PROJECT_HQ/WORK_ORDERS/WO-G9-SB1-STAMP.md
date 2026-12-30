# WO-G9-SB1 — PM Plan Stamp

- PM (Opus, gates PM) APPROVAL — WO-G9-SB1 plan v2 (final commit `895e01d`, plan file SHA-256 `c943c796b1ac7aba6f89358437656c0de99f91a19536f417115bc95dff267c6c`), Big/risky (data, gate exit).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G9-SB1-plan-v2.md` (frozen; changes need a new version and a new stamp). Earlier versions kept: v1 `96ee147`, v2b `edb68c6`, v2c `820308b`.
- Reviews: Neon v1 GO-WITH-FIXES → v2 GO; GPT Sol (fresh) v1 NO-GO → v2 NO-GO (1 blocker) → v2c GO-WITH-FIXES → fixed in v2d (instrumentation of proof children allowed and listed; held assertion applies to S1/exit runs, S0 reports its real path).
- Top PM rulings: option C (one held pin per process + generation); held is the only behaviour (no switch, no environment variable); the full G3 test and proof set runs on the new code at exit; acceptance is measured only (frozen parameters in `autorag/config/g1_config.yaml` section `g9_store_fairness`, values in plan §6; hash of `g1_config.yaml` at the v2d commit: `203fea11d3236ab42b0836269ec474483d117366bbe0ab20e31dfdc4a053008d`; the section does not exist at this commit and is added at S0 with the plan §6 values, the report then records the new file hash); `per_read` removed.
- Order (binding): tests-first incl. the G3 step-5 hold test → S0 baseline measurement + the prototype (early indicator only) in a TEST SLOT → build S1 → full G3 proof set + T1/T2 measurement → audit.
- Worker briefs must cite this stamp; workers refuse without it. Every report lists removed/reversed tests/assertions (old → new).
