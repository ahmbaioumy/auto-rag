# G0 Fix Round 4 — Worker Report

- **Work Order:** `WO-G0` (Fix Round 4)
- **Stamp:** `PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md` (plan SHA-256 `29dcb14e…`)
- **Approval:** Opus (PM), owner approved round 4 on 2026-12-15
- **Tier:** Normal
- **Date (UTC):** 2026-12-15
- **Branch:** `master` (local only; nothing pushed)
- **Worker rules honored:** no skills, no `~/.claude`, no relays or other models.

## VERDICT

**PASS.** All fix items landed as separate local commits and every gate command passes. After the round-4 audit (GPT Sol, 2 major findings), the 3-min soak keeps one max poll gap across readiness + soak and returns `all_passed: true` with `health_probes_ok 6/6`, `non_allowlisted_sockets 0`, `readiness_max_poll_gap_ms 463.69`, `max_poll_gap_ms 463.69`. check_kit is now fail-closed with an explicit 60-entry ignore list; prefix/suffix rules never exempt a real config group (exact entries only), and a self-check rejects any prefix rule overlapping a real group.

## COMMITS

| Item | Commit | Summary |
|---|---|---|
| 0 | `2e7f4a6` | archive round-3 reports |
| 1 | `0297ef7`, `72742fd` | wait for `llama-server /health` before soak timer; egress polling covers the wait; one max gap across readiness + soak (`-7`) |
| 2 | `8cc3aef` | forwarder timeouts moved to config; drop `valid_hours` default |
| 3 | `5f73ff3` | strict `dynamically_replaceable=true` for LGPL-2.1 pymssql |
| 4 | `44a16e9`, `5143105`, `G0-fix4-10` | check_kit scans all active docs; `-8` makes it fail-closed with an explicit ignore list; `-10` stops prefix/suffix rules exempting real groups + adds a self-check; restamp |
| 6 | `64a57a8`, `G0-fix4-6b` | OWN-21 fix-loop escalation rule in kit `OWNER_DECISIONS.md` + `CLAUDE.md` (corrected in 6b); restamp |
| 5 | `469d942` | refresh `G0-EVIDENCE.md` with observed outputs |

## CHECKS RUN (after item 6)

| Check | Command | Result |
|---|---|---|
| Autorag tests | `python -m unittest discover -s autorag/tests -t .` | `Ran 41 tests … OK` |
| Kit tests | `python -m unittest discover -s tests` (kit root) | `Ran 124 tests … OK` |
| Kit checker | `python …/tools/check_kit.py` | `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 map_rows=100 doc_refs=380 docs=3` |
| Bundle check | `python …/build_v64_bundle.py --check` | `V64_CHECK_OK members=249 local_links=99 sha256=e6d16ed2…` |
| Manifest verify | `python -m autorag.tools.manifest --verify …` | `{"status": "PASS", "manifest_sha256": "AFBD2A1B…", "verified_assets": 30, …}` |
| Skill/agent frontmatter | `python …/tools/check_agent_skills.py` | `SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13` |
| Check 12 | CHECKS.md command | `ZERO_IT_POC_OK files=20 violations=0 self_test=PASS` |

## PER ITEM

### Item 0 — Archive round-3 reports (`2e7f4a6`)
Added `G0-fix2-rebuttal.md`, `run-G0-reaud3A.md`, `run-G0-reaud3B.md`, `run-G0-val3a.md`, `run-G0-val3b.md` under `PROJECT_HQ/WORK_ORDERS/`. No code change.

### Item 1 — Soak health readiness (`0297ef7`, `72742fd`)
- `g0_proofs.yaml`: new `soak_server_ready_timeout_sec` (120.0) and `soak_server_ready_poll_sec` (0.5); `soak_initial_health_delay_sec` description clarified to "measured from soak start, after server readiness".
- `prove_zero_egress.py`: new `wait_for_server_ready()` (polls `/health`, ticks egress every soak poll interval, caps each readiness probe at the tick interval so it cannot create a >500 ms blind spot). Soak timer starts only after readiness; cadence counters are NOT reset at soak start (round-4 audit `-7`); readiness ticks still scan sockets. New JSON fields `server_ready_wait_sec`, `server_ready_poll_ticks`.
- Tests: 3 new (`ticks_egress_until_ready`, `ticks_egress_more_often_than_probe`, `fails_clearly_on_timeout`); suite 9/9 OK.
- Observed: `server_ready_wait_sec=3.97`, `readiness_max_poll_gap_ms=463.69`, `max_poll_gap_ms=463.69` (one max across readiness + soak; never reset), `health_probes_ok=6/6`, `non_allowlisted_sockets=0`, `all_passed=true`.

### Item 2 — Hard-coded forwarder timeouts (`8cc3aef`)
New config keys under `off_fwd_016`: `fwd_upstream_connect_timeout_sec` (5.0), `fwd_shutdown_join_timeout_sec` (2.0), `fwd_bridge_join_timeout_sec` (5.0), `fwd_accept_poll_sec` (0.2). `_generate_ephemeral_ca_and_server_cert` lost its `valid_hours=1` default (caller always passes config). Proof re-run: `component_checks_pass: true`.

### Item 3 — LGPL `dynamically_replaceable` regression (`5f73ff3`)
`manifest.py` LGPL-2.1 branch now requires strict `dynamically_replaceable is True` in addition to `dynamic_link` and `unmodified`; `asset is None` message updated. Tests: positive case updated and 4 new negative cases (missing/False/string/int). `test_manifest` 6/6 OK; manifest verify PASS.

### Item 4 — check_kit coverage (`44a16e9`, fail-closed in `5143105`, real-group carve-out in `G0-fix4-10`)
- Scan scope widened to every `*.md` under the kit root except files marked `HISTORICAL` in `docs/KIT_FILE_MAP.md` (parsed from column 6; `CX_Knowledge_Assistant_Build_Kit/` prefix stripped).
- **Fail-closed decision (`5143105`):** every backticked `word.word` token in an active doc is a config reference and must resolve to a schema/G1/pack/legacy key, unless it matches `IGNORE_CONFIG_REF_RULES` in `check_kit.py`. The earlier "known group OR known key" heuristic silently skipped tokens where both parts were unknown (e.g. `ap.test_mod`); it was removed. The ignore list is one tuple of `(kind, value, reason)` entries (suffix/prefix/exact, 60 entries: 22 suffix, 25 prefix, 13 exact) covering file extensions, Python/OS module attributes, SQL table.column objects, domain-pack names, and a few exact external field/product names.
- **Real-group carve-out (`G0-fix4-10`, GPT Sol finding):** prefix/suffix rules no longer apply when a token's group is a real schema/G1/pack group — only `exact` entries may exempt such a token, so `logging.levle` and `auth.json` fail. The `logging.` prefix rule was removed (no `logging.*` token exists in active docs, so 0 exact tokens were added). A self-check (`_validate_ignore_rules`) runs every `check_kit` invocation and fails if any prefix rule equals or starts with a real group + `.`.
- Added pack keys `diagnosis.checks`, `files.definitions`; added `LEGACY_REMOVED_KEYS` with `evaluation.mapping_accuracy_min_pct` (removed by D21, cited only in CHANGELOG) so no kit doc is edited.
- Tests: misspelled-group rejection, HISTORICAL/legacy exclusion, real-group typo FAIL, real-group valid key OK, exact-ignore exemption, self-check collision; `test_check_kit` 9/9 OK.
- Result: `doc_refs` 267 → 380 (380 non-ignored tokens), `KIT_CHECK_OK` with no doc edits.

### Item 6 — OWN-21 fix-loop rule (`64a57a8`, corrected in `G0-fix4-6b`)
- `K\docs\OWNER_DECISIONS.md`: `OWN-21` row: "After a fix loop fails 3 rounds: PM writes a short fix plan for the open items and assigns the next round to a different worker model if one is available; only if none is available, stop and ask the owner. (owner 2026-12-15)". Applied column: "Applied in WO-G0 fix round 4: rounds 1-3 agy Hydrogen, round 4 OpenCode DeepSeek."
- Repo `CLAUDE.md`: matching one-line rule under `## Core Rules`.
- The earlier proof-integrity wording was removed; it is not recorded as an owner decision.
- Kit restamped: `RESTAMP_OK members=249 zip_sha256=e6d16ed2…`, `MANIFEST_sha256=e2a53e08…`.

### Item 5 — Evidence refresh (`469d942`)
`G0-EVIDENCE.md`: title and Step 4/7/10 rows updated; stale `267 refs`, old soak numbers, and old restamp/bundle hashes replaced with the values observed this round; each gate is quoted with its command; new "Fix Round 4 — Readiness-Gated 3-Min Soak" block and refreshed manifest trust-anchor block.

## REMAINING LITERALS (item 2) — kept with reasons

| Literal | Location | Reason kept |
|---|---|---|
| `recv(4096)`, `recv(1024)` | `prove_off_fwd_016.py` bridge/server | data-plane buffer sizes; not a wait/timeout, protocol detail |
| `listen(5)` | TLS server & forwarder | OS listen backlog, protocol fact |
| bind port `0` | TLS server & forwarder | ephemeral port chosen by the OS, protocol fact |
| `timedelta(minutes=5)` | cert not-before backdate | fixed X.509 backdate skew, not a runtime wait |
| `--duration-min` | CLI | operator input, already validated |

## GATE OUTPUTS

```text
$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 41 tests in 1.949s
OK

$ (kit root) autorag_staging\python\python.exe -m unittest discover -s tests
Ran 124 tests in 0.780s
OK

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 map_rows=100 doc_refs=380 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=e6d16ed2babdbf9b8ed5a081eb5766e4cf924d85e8b52507a085f7fb6f0ce303

$ autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag/manifests/offline_manifest.json --anchor autorag/manifests/manifest_anchor.sha256 --root autorag_staging
{"status": "PASS", "manifest_sha256": "AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267", "verified_assets": 30, "dpapi_anchors_verified": 0}

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_agent_skills.py
SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only

$ (kit root) Check 12 (CHECKS.md:123)
ZERO_IT_POC_OK files=20 violations=0 self_test=PASS
```

### Item 1 proof (3-min soak, detached)

```text
$ autorag_staging\python\python.exe -m autorag.proofs.prove_zero_egress --mode offline_soak --duration-min 3
{"proof": "offline_soak", "timestamp_utc": "2026-12-15T05:34:01.029915+00:00", "observation_mode": "guard-active, connected", "manifest_verified_before_launch": true, "manifest_verified_assets": 30, "dpapi_anchors_verified": 1, "network_interfaces_snapshot": {"non_loopback_adapters_up": ["Wi-Fi"], "nic_disconnected": false}, "duration_min_requested": 3.0, "server_ready_wait_sec": 3.97, "server_ready_poll_ticks": 15, "readiness_max_poll_gap_ms": 463.69, "elapsed_sec": 180.1, "poll_interval_ms": 200, "max_poll_gap_ms": 463.69, "mean_poll_gap_ms": 220.33, "total_polls": 833, "health_probes_ok": 6, "expected_health_probes": 6, "unreadable_socket_errors": 0, "non_allowlisted_sockets": 0, "violations": [], "pass_marks": {"max_poll_gap_limit_ms": 500.0, "expected_health_probes": 6, "require_disconnected": false, "checks": {"zero_non_allowlisted_sockets": true, "zero_unreadable_socket_errors": true, "max_poll_gap_within_limit": true, "health_probes_meet_expected": true}, "all_passed": true}, "status": "PASS"}
```

## SKILL STEPS APPLIED

- **`config-first` rule 1** (new values as config keys with default/description): `soak_server_ready_timeout_sec`, `soak_server_ready_poll_sec`, `fwd_upstream_connect_timeout_sec`, `fwd_shutdown_join_timeout_sec`, `fwd_bridge_join_timeout_sec`, `fwd_accept_poll_sec` in `g0_proofs.yaml`.
- **`config-first` rule 7** (move literal timeouts): forwarder join/connect/accept timeouts and the dropped `valid_hours` default.
- **`test-golden` rule 6** (negative + positive tests): strict-boolean `dynamically_replaceable` cases; misspelled-group vs HISTORICAL/legacy config-ref cases; readiness success/timeout/cadence tests.

## NEXT ACTION

Round-4 work is complete and committed locally. PM/Opus may now audit the diff and decide whether to accept round 4, run the owner Airplane-mode soak, or proceed to the next gate.
