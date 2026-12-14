---
name: evaluation
description: Use when building or running evaluation suites, spike marks, gates, held-out tests or the model bake-off.
---

# Evaluation

Source: `docs/EVALUATION.md`.

- Separate categories E1-E20, each with its own gate (E5 Arabic questions is **deferred, D5**: in no gate list); E2, E3 and E17 share the spike A1 thresholds (D21, `evaluation.structure_f1_min_dev` and `structure_f1_min_heldout`); spike marks in `docs/SPIKE_v5_AUTO_BUILD.md` §5. Never combine into one score.
- Zero-failure categories: E6, E7, E8, E9, E10, E11, E12, E13, E14, E15, E16, E19 (config `evaluation.zero_failure_categories`).
- Run every suite on all dev sets; held-out sets are run only by the evaluation harness outside the build workspace, and only they decide go/no-go. CC_POC and CC_POC_VARIANT must give identical numbers.
- M1 counts every wrong number, labelled or not. Calibration is fitted on dev, scored on held-out, with a Wilson lower bound pooled across item types (per-type bounds are reported only, D24).
- Probabilistic tests: run `evaluation.probabilistic_runs` times; gate on the worst run.
- Number-leak check (E9): every number in an answer must appear in tool results.
- Never edit golden answers; report suspected errors with evidence.
- v6/Q18/Q19/Q22: report pure deterministic, pack-only, model-candidate and combined ablations; include misleading inclusion/fan-out, grain, ACL, deletion and unknown-industry controls. Keep held-out questions separate. Tuning is accepted only with measured held-out gain and reversible rollback. A fixture harness does not prove the absent product runtime.
