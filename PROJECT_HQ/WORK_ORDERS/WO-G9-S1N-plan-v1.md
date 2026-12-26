# WO-G9-S1N plan v1: local model server inside a zero-capability AppContainer, over a Unix socket

Base: `g9-build` @ `23bc0ce`. Plan only, nothing run. Tier-F (egress, ACL, offline). Standard user only (OWN-19).
Evidence: `Auto_RAG\PROJECT_HQ\WORK_ORDERS\run-netscout\attempt-1\result.json`, `run-netscout-repro\result.json`.

## 0. Scope and order
- Covers `engine_type = bundled_llama_cpp` only. `company_model_api`, its TLS/ACL path and the fallback rules are unchanged. See Q1.
- Precondition: G6 is merged to `master`, then into `g9-build`. Reuse `autorag/engine/appcontainer_worker.py` (g6-build `d08f753`). It is not on `g9-build` today.
- **S0 spike first** (HOLD gate): pinned Python does ctypes `AF_UNIX` connect, `socket.socket(fileno=fd)`, `http.client` streaming and timeout against the contained server. Only ctypes-only send/recv was proven, not this combination. Also confirm the egress watchdog can psutil-scan the contained child.

## 1. Design (letters = approved list)
- **Transport (a):** new `engine/uds_http.py`. ctypes does only `socket()`/`connect()`. Then `socket.socket(fileno=fd)`, an `http.client.HTTPConnection` subclass that overrides only `connect()`, and a thin `httpx.BaseTransport` over it. Socket timeout maps to `httpx.ReadTimeout`, `OSError` to `httpx.TransportError`, so deadline, cancel and retry code stays. No HTTP parsing of our own. The helper refuses any path outside our socket folder, because a ctypes connect bypasses `SocketGuard`.
- **Adapter:** `ModelSlotConfig` gets `socket_path`. When set: `UdsTransport`, no `allow_loopback_port`, and `build_guarded_httpx_client` accepts this transport without any TCP allow-list entry (no placeholder TCP port is opened to the guard). `/health` uses the same transport. `LlamaServerProcess.start()` returns the socket endpoint and has no TCP fallback.
- **Launch:** new `engine/llm_sandbox.py` calls G6 `launch_worker`. Changes to G6, kept minimal: (1) refusal message is a parameter (today hard-coded `MSG-DOC-12`); (2) a `on_grant` hook so each grant is written to disk before `icacls`; (3) Popen-like `poll/returncode/terminate/kill/wait` so `EgressGuard` halt still stops it. Pass `env=build_llama_env()` (never `None`, which inherits). A thread drains the output pipe and keeps a bounded tail.
- **Stale socket (b):** unlink only `<slot>.sock` directly inside our folder, and only if (1) we hold the slot lock (`msvcrt.locking` file, released by the OS on death) and (2) a connect probe is refused. Use `os.lstat`/`os.unlink`. Never follow links, never delete a regular file.
- **Folder (c):** default `%LOCALAPPDATA%\AutoRAG\s`; override `model.local_socket_dir`. Restrict with `win_owner.restrict_to_owner`, then add the container. An override must be empty or contain only our files, and must not be, contain or sit inside any data, config, vault or backup folder (otherwise the M grant would expose them). Length check at settings save and at start: UTF-8 bytes of the full path <= 107.
- **ACL (d):** stable profile name per install, so the SID is repeatable. Grants, and nothing else:

| Target | Right |
|---|---|
| `llama_cpp` folder | `(OI)(CI)(RX)`, recursive |
| the one model `.gguf` file | `(R)` |
| socket folder | `(OI)(CI)(M)` |

  Ledger (owner-only file): record, then grant. Grants are reference-counted, so stopping server A does not revoke for server B (model swap). Last stop: revoke, then recursive check; leftovers stay in the ledger and are audited. Start: reconcile (revoke everything in the ledger, including old-version paths; drop missing paths; grant afresh). This repairs crashes and app updates.
- **Job (e):** `ActiveProcessLimit=1`, kill-on-close (G6 job code).
- **Fail closed (f):** any failure in folder, ACL, profile, launch, job or health means no local model, no TCP, no unconfined `Popen`. Partial grants are rolled back. New `MSG-MOD-11`: "The local AI model could not be started in its protected sandbox ({reason}), so it was not started. Check Settings > Model or ask your administrator." `MSG-MOD-12`: "The local AI socket folder path is too long ({length} of {limit} bytes). Choose a shorter folder in Settings > Model." Checked: `MSG-OFF-05` speaks of a failed answer, `MSG-DOC-12` of the document worker; neither fits. Admin record: audit event `model_refusal` / `MSG-MOD-11` with scrubbed reason.
- **Binaries and flags (g):** remove `llama-connect.exe` from staging/package; `verify_manifest` fails if it is present; refresh tree hash and anchor. Add `--connect`, `--rpc` to `llama_forbidden_flags` (`--model-url`, `-hf*` already there). Same stripping for `=value` form; `LLAMA_ARG_*` already stripped from env.
- **Settings (i):** `config.schema.yaml` + `default.yaml`, each with label, help, recommended, screen: `model.local_socket_dir` (blank = automatic), `model.local_isolation` (locked, read-only `appcontainer_uds`; no off switch), `model.local_start_timeout_sec` (only if no existing key fits). OS constants (108 limit, rights, forbidden files, profile prefix) go in `g1_config.yaml`, as in G6/G9. Manual + glossary text (AppContainer, socket file, sandbox) added to `G9-MANUAL-DRAFT.md`.
- **Speed (h):** new `proofs/prove_g9_s1n_speed.py`. Quiet PC, no other lane. Same binary, model, prompt, seed, threads. 1 warm-up discarded, then 5 runs each, current TCP vs container. Record TTFT, tokens/s (median, min, max), start time, peak memory in `G9-S1N-SPEED.md`. No target change.
- **Records (j):** `07_DECISIONS_LOG.md` entry `D-G9-S1N`. `BACKLOG.md` G10 items: on a real company PC, standard user, confirm profile creation is allowed by policy/antivirus, install and data paths work, long/non-English user name, ACL undo, UDP to a LAN trap not delivered, speed.

## 2. Files
- New: `autorag/engine/{uds_http,llm_sandbox}.py`, `autorag/proofs/prove_g9_s1n_speed.py`, the tests below.
- Change: `engine/{model_adapter,appcontainer_worker,egress_guard}.py`; `tools/manifest.py`; `config/g1_config.yaml`; `manifests/{offline_manifest.json,manifest_anchor.sha256}`; `proofs/prove_g1_{model_swap,vertical_slice}.py`; `tests/test_g9_llama_child.py`.
- Kit (back up to `_backup_before_G9/` first): `config/{config.schema.yaml,default.yaml,strings.en.yaml}`; `build_v64_bundle.py --check` only, then restamp.
- HQ: `07_DECISIONS_LOG.md`, `BACKLOG.md`, `G9-MANUAL-DRAFT.md`.

## 3. Tests (each must go red when its protection is removed; show the mutation run)
| Test (`autorag/tests/`) | Protection removed |
|---|---|
| `test_g9_s1n_transport::test_streaming_chat_over_uds`, `::test_cancel_and_deadline_over_uds`, `::test_no_tcp_connect_or_listener` | UDS transport replaced by TCP |
| `test_g9_s1n_transport::test_helper_refuses_path_outside_socket_dir` | path guard |
| `test_g9_s1n_socket::test_stale_sock_removed_then_starts` | cleanup |
| `::test_live_server_sock_not_removed`, `::test_nothing_outside_dir_or_non_socket_removed` | lock/probe; folder/type check |
| `::test_too_long_path_message` (incl. non-ASCII bytes), `::test_override_overlapping_data_dir_refused` | length check; overlap check |
| `test_g9_s1n_acl::test_exact_grants_and_present_after_grant` (positive control: the recursive check really sees the SID) | extra/missing grant; blind checker |
| `::test_ledger_written_before_grant` | record order |
| `::test_crash_then_start_repairs`, `::test_updated_file_regranted`, `::test_stop_one_keeps_other` | reconcile; refcount |
| `::test_teardown_recursive_no_sid_left` | revoke |
| `test_g9_s1n_container::test_inside_cannot_reach_tcp_loopback_or_lan_and_cannot_read_vault_db_backup` (with outside positive control) | capabilities zero / AppContainer attribute / grant scope |
| `::test_second_process_refused` | job limit |
| `::test_env_is_clean_in_child` | explicit env |
| `test_g9_s1n_failclosed::test_each_step_failure_no_unconfined_start` (profile, ACL, launch, job, health), `::test_message_and_audit` | fail-closed branch; message/audit |
| `test_g9_s1n_flags::test_connect_rpc_url_hf_stripped`, `::test_forbidden_exe_fails_manifest` | flag list; manifest check |
| `test_g9_s1n_settings::test_schema_metadata_and_locked_isolation` | metadata; lock |

Windows tests must not skip silently on Windows: a skip fails the gate.

## 4. Gates
1. S0 spike passes. 2. Affected modules green locally; full suite green on the private Windows CI runner. 3. Mutation evidence for every table row. 4. Real pinned server + model: chat, cancel, restart after kill, no listening TCP port, no SID left in ACLs. 5. Speed recorded. 6. `check_kit`, `--check`, literal scan, core purity green. 7. Two auditors + challenger, at least one non-Claude if a Claude builds; then PM.

## 5. Risks and HOLD routes
| Risk | Route |
|---|---|
| S0 fails (`fileno=`/`http.client`/timeouts) | HOLD. PM choice; no own HTTP code without approval |
| CI runner or company PC blocks AppContainer | HOLD. Stays fail-closed; `company_model_api` still usable; G10 decides |
| Watchdog gets AccessDenied on the child (fails closed) | HOLD at S0 |
| Non-ASCII socket path rejected by server | admin override to ASCII folder; record in G10 |
| `icacls` shows a profile name, not the SID, so checks pass blindly | positive-control test; if red, compare ACEs via `win_owner.read_acl` |
| Slow start (recursive ACL) or slower answers | record, PM decides |
| Residual: inside, UDP `sendto` returns success and a raw ICMP socket can be created | LAN trap got nothing; internet delivery not provable offline. State in decision log; watchdog stays |
| Same Windows user can still connect to the socket | no worse than loopback TCP today |

## 6. Rollback
Revert the S1-N commits and the kit files from the backup; rebuild manifest anchor. Before reverting, run the ledger reconcile in revoke-only mode and delete the AppContainer profile. No data migration. There is no runtime off switch.

## 7. Out of scope
`company_model_api`; user-supplied local server (`openai_compatible_local`); document worker (G6) behaviour beyond the three parameters; LPAC; firewall, admin, ETW, pktmon; G0 TCP proofs (`prove_llm_loopback.py`, `prove_zero_egress.py`); shared-PC modes; speed targets; G10 itself.

## 8. Open questions for PM
- Q1: The schema default is `openai_compatible_local` (user's own server over TCP), so S1-N does not protect a default install. Recommend: owner/PM decides whether the POC default becomes `bundled_llama_cpp`.
- Q2: The folder also ships `llama.exe`, `llama-cli.exe`, `ggml-rpc-server.exe` and more. Recommend an allow-list (only `llama-server.exe` as executable), wider than the approved `llama-connect.exe` removal.
- Q3: Wait for the G6 merge (recommended), or copy its launcher early and reconcile later?
