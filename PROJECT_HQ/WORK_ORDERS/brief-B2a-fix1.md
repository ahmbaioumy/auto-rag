WORKER RULES: no skills, no ~/.claude, no relays or other models.

# TASK: Rebuttal + fix round 1 for WO-B2a (same scope v4, same 7 files only).
Two independent auditors reviewed your build. Answer EACH finding below with `fixed` (show the change) or `disagree` + evidence (file:line / command output). Findings within the frozen scope only; do not touch any other file. Do not commit. Python -B; delete any __pycache__.

## Findings
F1 [major, GPT Sol + Sonnet] Overflow/non-finite results: finite inputs can yield inf/NaN or raw OverflowError, breaking fail-closed + strict JSON. Probes: erlang_c required_agents(volume=1e308, aht=300, …) → OverflowError; evaluate(1e200,1e200,20,5,1800,'Voice') → traffic_erlangs inf; decompose with offered/forecast_volume=1e308, aht/forecast_aht=2 → NaN with L2; backlog rows {opening_backlog:0, received:1e308, handled:0, closing_backlog:1e308} → NaN demand, identity_ok true. Fix: every intermediate/output must be finite; non-finite or overflow → PluginInputError (plain language). Wrap arithmetic so no raw OverflowError escapes.
F2 [minor→fix, Sonnet] erlang_c search has no practical bound: volume 1e8 (A≈1.7e7) runs >30 s, manifest timeout_ms 2000. Add a documented traffic cap (e.g. A above a stated limit → PluginInputError "workload too large for this model"); keep DV-05 (A>500, e.g. A=1000 and A=10000) computing correctly. Document the cap in the SPEC.md addendum (append only).
F3 [major, GPT Sol + Sonnet] Tests can pass with wrong code. Add/strengthen in tests/test_wfm_plugins.py:
  - assert manifest supports_channels per plugin equals the expected lists (Voice; Voice/Chat/WhatsApp; Email/Complaint) and matches behaviour;
  - DV-05: assert exact N=1015 and SL to 1e-9 for A=1000 (volume 6000 case) — fail on 1001/1.0;
  - DV-19: assert the numeric timing_residual for a constructed 2-interval case against the workload-weighted formula computed by hand in the test;
  - P5 backlog: assert demand_effect 1477.22 and capacity_effect 1195.44 (to 0.01), not just > 0;
  - backlog + decomposition bad inputs: NaN, inf, bool, negative;
  - F1 overflow probes above → PluginInputError, and every output passes json.dumps(allow_nan=False).
F4 [check] tests import yaml (tests:32). Confirm PyYAML is already used by existing kit tests/tools (cite file:line). If not, replace with a stdlib parse of the few manifest lines needed.

## After fixes
Recompute sha256 of each changed plugin into manifest.yaml. Re-run gates from I: unittest (all OK), check_erlang.py ALL PASS, validate_pack.py definitions.yaml PASS. Confirm only the same 7 files differ from C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_B2a.

## Report
REBUTTAL: F1..F4 each fixed|disagree + evidence
CHECKS RUN: n/total with output lines
NEW HASHES: 3 lines
NEXT ACTION: one line
