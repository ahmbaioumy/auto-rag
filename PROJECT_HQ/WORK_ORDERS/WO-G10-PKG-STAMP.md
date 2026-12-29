SUSPENDED 2026-12-22 (top PM, Dr.RAG audit 6): Approved-to-start withdrawn until v3 is verified and re-stamped.

# WO-G10-PKG — PM Plan Stamp

- PM: Opus PM, 2026-12-22. Authority: Opus PM approves plan v2 for build under `OWN-20`, Lean bar 2026-12-21 (`07_DECISIONS_LOG.md`).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md`, SHA-256 `5e8d74cfa7388994816ecaa9f3fd5f18fa53235ad690b9e5eece7268abd4126d` (frozen; changes need a new version and a new stamp).
- Tier: F (offline packaging, dependencies, backup encryption, uninstall, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: v1 plan author GPT Astra (`gpt-6-astra`). v1 challenge agy Gemini Neon (`run-G7G10-planchal`, `WO-G7-G10-plan-v1-CHALLENGE.md`). v2 writer main-account Claude Sonnet. Verify-only re-check agy Neon (`run-G7G8G10-planverify2`): HOLDS after the plan line-17 split (applied before this SHA-256). Writer judgment calls (a)–(e) ACCEPTED by Neon.
- Builder lane & Rule A7: builder lanes are assigned at dispatch. The plan writer (Sonnet) never builds oracle/metric-checked code for G10; the result challenger is never Sonnet. Never review own work.
- Merge order: `g5-build`, G4, G6, G7, G9, G8, G10.
- Scope highlights: portable offline package with hash-verified assets, rollback, encrypted backup/restore, local support export, standard-user uninstall and launcher startup/resume (closes `BL-G5-04`); `G10-PILOT` is human-only and separate from `G10-ENG`.
- Sequencing: G10 builds only after G3–G9 are merged and passed, in its own worktree; `G10-PKG-CONTRACT.md` (including the size budget) is frozen and PM-stamped before S-A.
- Gate rules: zero internet runtime egress; bind `127.0.0.1`; standard-user `single_pc` (`OWN-19`); back up approved kit edits to `_backup_before_G10/` and validate with `build_v64_bundle.py --check` only; never run `build_golden.py` or `run_core_harness.py`.
- Approved to start: S-A per plan, after its listed dependencies merge to `master`.

## v3 STAMP 2026-12-22

- PM approval: Opus PM; top PM pre-approved 2026-12-22 on condition that the Hydrogen re-check HOLDS (it does).
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v3.md`, SHA-256 `898ae079f693867a56de67e4e47f58c52cfba9c0a8b8bc87ad3a75811041cfbe` (taken after the last edit; frozen; changes need a new version and a new stamp).
- This stamp **REPLACES the suspended v2 stamp** above; the SUSPENDED line applies to v2 only.
- Verify: `PROJECT_HQ/WORK_ORDERS/run-G7G8G10-v3verify-hyd/` (agy `gemini-4-hydrogen-medium`, 11 items + rulings, file:line). It found G7 HOLDS, and G8 and G10 needing one wording fix.
- Re-check: `PROJECT_HQ/WORK_ORDERS/run-v3-recheck-hyd2/` (same model): the changed lines HOLD and the three plan SHA-256 values match.
- Start conditions (the plan entry line): "Entry: G3 exit stamped; G4-G9 merged and passed (G7 full pass and envelope, G8 UI/study, G9 controls)."
- **OD-06 real company share:** that row stays **OPEN** in G10-ENG, never PASS, until it is proven at the pilot.
- Independence: v1 written by GPT Astra, v2 and v3 by Claude Sonnet, v3 verify by agy Hydrogen. The result challenger for this plan is never GPT Astra or Claude Sonnet.
- Approved to start: S-A per plan v3, once the start conditions above are met.

## Top PM addendum 2026-12-22 (Dr.RAG audit 9; stamp note only, no plan edit)
- Top PM approved 22/12: 5 tries per code (`auth.lockout_after_failures`, cancels only the code), bootstrap 10,000 / 95% / seeded.
- G10-ENG may START when: G3 exit stamped; G5, G4, G6, G9 merged and passed; G7 has its dev-PC engineering pass; G8 engineering merged and passed incl. the DOM test covering every G7 key.
- The G8 user study does not block the START of G10-ENG; it must pass before the pilot; anything it finds is fixed first.
- The target-PC speed and accuracy run uses the G10-ENG package, on the pilot PC, by a standard user, with G7 frozen numbers; it must pass BEFORE any pilot user starts. If the target PC misses the G7 numbers: HOLD, raw results to the top PM; no lowering of targets.
- Status words are exactly: G7 = "engineering pass, not final"; G8 = "engineering pass, study open"; G10 = "engineering build, not released". No record, summary or commit message may shorten these to "passed".
- Start condition also includes: G5 merged and passed.
- Named row: "llama-server and onnxruntime start on a PC without VC++" - blocks the G10 package + pilot, not S-B1. Route 1 = runtime already on the pilot PC (start check + clear message, no admin); route 2 = app-local official Microsoft VC143 CRT files from the official redistributable only, owner OK before any download; route 3 dropped. The VS 2022 Community redistributable licence clause is cleared with the owner (via the top PM) BEFORE the G10 build (record the exact distributable-code clause and whether it covers handing the app to a company; if unclear = open question). Test: load only the app folder and show each DLL's load path.
- Owner decision 22/12 (`OWN-24`): the built-in runner is the default engine (from the S1-N build on); G10 ships the engine; VC++ files only if the route 2 fallback is used; the model file is NOT a required package part (first-start step "choose your model file"); package size + model licence stay in the same list.
- Owner decision 22/12: the pilot PC has a writable company network folder for encrypted backups; `OD-06` unchanged; the real folder is tested by a standard user before the pilot; the path is typed by the admin on the settings page (row stays OPEN in G10-ENG until then).
- G10 items from rulings: the shipped app trusts no stray `.pyc` (private pycache prefix or start refusal) + planted-`.pyc` test; G10 proofs on a clean folder; AppContainer pre-pilot check on the real PC; LGPL `lxml` paper check (3 points) before G10; update migration rule from the first release; 5-wrong-passwords note for the manual.
