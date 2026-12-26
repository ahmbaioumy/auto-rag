# WO-G9-S1N plan v3: bundled model server inside a zero-capability AppContainer, over a Unix socket

Base: `g9-build` (code at `23bc0ce`). Supersedes v2 (`a72641a`). Plan only. Tier-F (egress, ACL, offline). Standard user only (OWN-19).
Evidence: `Auto_RAG\PROJECT_HQ\WORK_ORDERS\run-netscout\attempt-1\result.json`, `run-netscout-repro\result.json`, S0 probe `Desktop\s1n-s0-probe\` (`s0_probe.py` SHA-256 `af415ff9...36e761`, `results.json`). Reviews answered: agy Neon on v1 (§9), GPT Astra challenge on v2 (§10, GO-WITH-FIXES).

## 0. Scope, rulings, order
- The sandbox covers `engine_type = bundled_llama_cpp`. `company_model_api`, its TLS/ACL path and fallback rules are unchanged.
- **Build waits for the G6 merge into `g9-build`** (ruling Q3). Reuse `autorag/engine/appcontainer_worker.py` (g6-build `d08f753`). Pruning `autorag_staging/llama_cpp` and refreshing `offline_manifest.json` / `manifest_anchor.sha256` happen with that merge, when other lanes are told, because the folder is shared.
- **S0 passed (probe), repeated as a product test.** Run by agy Helium, standard user: ctypes `AF_UNIX` connect -> `socket.socket(fileno=)` -> `http.client` against `llama-server --offline` in a zero-capability AppContainer, job limit 1. Health, completion (1.3 s), stream (33 chunks, first token 0.34 s), cancel, 2 s timeout and 3 restarts passed; Python closed the handle exactly once. The probe used `/completion`, a 45-byte path and an ASCII user; it is not product evidence.
- **S0b (first build step, HOLD gate; not covered by S0; throwaway scripts reusing the S0 probe):** (i) psutil `net_connections` on the contained child without AccessDenied; (ii) `os.lstat` / `st_reparse_tag` on a socket, a file, a symlink, a junction; (iii) inheritable folder ACL lets the parent connect to and unlink a child-created `.sock`; (iv) `icacls` behaviour on a folder holding a socket, and, with a positive control, whether it prints the SID or a profile name; (v) pinned `llama-server --help` flag audit (`--service-sock`, MCP/tool proxy flags). Added from the challenge: (vi) grant/start/stop/revoke as a standard user under the intended install layout (runtime and model outside Desktop copies; repeated on a company PC at G10); (vii) a file readable by `ALL APPLICATION PACKAGES` is detected (and confirm it is readable inside), and a failed revoke then restart; the Windows credential store is unreadable inside; (viii) job-list creation with the AppContainer attribute, and parent killed right after process creation; (ix) rename-to-backup then replace of granted runtime and model files, both locations inspected. Product tests in §3 repeat (vi)-(ix).
- **Contingency only (if the product test cannot reproduce S0):** a small contained relay over G6's inherited pipes, copying bytes to the server's `.sock`. Not built or planned further; it would need a new plan version and PM approval.
- **Default engine (Q1, owner level, Q26a):** `model.engine_type` stays `openai_compatible_local` in code and plan until the owner decides. Both answers are covered by **one switch of the default**: `config.schema.yaml` `default` and `recommended` (:1769, :1774), its help/description wording, and `default.yaml:198`, in one commit. Nothing else in S1-N differs. If switched to bundled, a model file must be set before first use.
- For `openai_compatible_local` the settings text (`model.engine_type` help and description) and the manual say plainly: **"the app cannot stop this server from using the internet"**. It stays loopback only. The egress watchdog stays on, but it watches the app and its child processes, not a server the user started. The offline proof is claimed only for the bundled server: manual, gate evidence, decision log and release notes all say so.

## 1. Design (letters = approved list)
- **Transport (a):** new `engine/uds_http.py`. ctypes does only `socket()`/`connect()`; then `socket.socket(fileno=fd)`, an `http.client.HTTPConnection` subclass overriding only `connect()`, and a thin `httpx.BaseTransport`. Fill the address by assigning `addr.sun_path = encoded` (probe lesson: `memmove` into `addr.sun_path` writes a temporary copy and connect fails with WSAError 10022). Socket timeout maps to `httpx.ReadTimeout`, `OSError` to `httpx.TransportError`, so deadline, cancel and retry code stays. No own HTTP parsing.
- **Path guard** (a ctypes connect bypasses `SocketGuard`): resolve the parent folder, require it to equal the socket folder; the name must be a bare `<slot>.sock` (no `..`); the entry must carry the AF_UNIX reparse tag (symlink, junction, ordinary file refused); full path <= 107 UTF-8 bytes. Do not `resolve()` the socket entry itself.
- **Adapter:** `ModelSlotConfig` gets `socket_path`. When set: `UdsTransport`, no `allow_loopback_port`, and `allowlisted_ports` / `socket_guard.allowlist` stay empty for that slot. `build_guarded_httpx_client` skips only the TCP target check, and only for a `UdsTransport` instance; `EGRESS_HALTED` refusal and redirect blocking still apply. `/health` uses the same transport. `LlamaServerProcess.start()` returns the socket endpoint; no TCP fallback. It gains an `audit_store` parameter so start refusals are recorded.
- **Launch:** new `engine/llm_sandbox.py` calls G6 `launch_worker`. G6 changes (defaults keep the document worker as today): (1) injected refusal callable (default `DocRefusal('MSG-DOC-12')`; the model path raises `ModelAdapterError` `MSG-MOD-11` and writes a `model_refusal` audit, so no `DocRefusal` escapes); (2) injected **ACL owner**: when given, `launch_worker` calls it to grant, and both `teardown()` and `_cleanup_partial()` call its `release()` and never revoke or delete the profile themselves; (3) Popen-like `poll/returncode/terminate/kill/wait` so an `EgressGuard` halt still stops it; (4) job membership at creation (below), which applies to the document worker too. Pass `env=build_llama_env()` (never `None`, which inherits). A thread drains the output pipe and keeps a bounded tail.
- **Socket check on Windows (b):** an AF_UNIX socket is an NTFS reparse point, not a POSIX socket type. Accept only `os.lstat(p).st_reparse_tag == IO_REPARSE_TAG_AF_UNIX` (`0x80000023`, in `g1_config.yaml`); never use `S_ISSOCK`/`S_ISREG` or `Path.exists()` for it. One helper serves stale cleanup, path guard, override-folder content check and teardown. Unlink only `<slot>.sock` directly inside our folder, and only if we hold the slot lock (`msvcrt.locking`, released by the OS on death) and a connect probe is refused.
- **Folder (c):** default `%LOCALAPPDATA%\AutoRAG\s`; override `model.local_socket_dir`. New `win_owner.restrict_dir_to_owner`: protected DACL with one owner ACE that is **inheritable `(OI)(CI)`** (`restrict_to_owner` is file-only and stays as is for auth files). Used for the socket folder and the ledger folder, so `.sock`, lock and rewritten ledger files inherit it. An override must be empty or hold only our files, and must not be, contain or sit inside any data, config, vault or backup folder. Length check at settings save and at start.
- **Approved location (fix 1):** reading a file does not give the right to change its permissions (`WRITE_DAC`). Before any grant, every target (each file and folder in the runtime tree, the model file, the socket folder) must be on a local fixed NTFS drive (no UNC, network or removable drive) and must open with `WRITE_DAC` as the current user. No elevation, no ownership change. Otherwise protected mode is refused with `MSG-MOD-13`: "The local AI files are in a place this app cannot protect ({path}: {reason}). Move them to a folder you own on this computer, for example under your user folder, then set it in Settings > Model." New setting `model.local_runtime_dir` (blank = the app's own runtime folder; allow-list and hash checks apply to whatever folder is used); the model stays `model.model_file`. The manual explains approved and unsupported locations. The same check runs when either setting is saved.
- **Protected data roots (fix 2):** "grants, and nothing else" covers only what we add; an ordinary AppContainer also gets whatever is granted to `ALL APPLICATION PACKAGES`. One function `protected_data_roots(cfg)` lists vault, app and audit databases, knowledge store, backup, config, chat/upload data and the ledger folder (also used by the folder-overlap check). At every start, before grants, read the DACL of each root and of every folder and file under it. Refuse (`MSG-MOD-11`, reason names the path) on: an ACE for `S-1-15-2-1`, `S-1-15-2-2` or our package SID (inherited ones included), a null DACL, or any DACL that cannot be read. A missing root is checked at its nearest existing parent, for inheritable entries. The app does not rewrite company permissions; the admin fixes them. `win_owner.read_acl` is extended to report a null DACL.
- **ACL (d):** stable profile name per install. Grants, and nothing else:

| Target | Right |
|---|---|
| `llama_cpp` folder | `(OI)(CI)(RX)`, recursive |
| the one model `.gguf` file per server | `(R)` |
| socket folder | `(OI)(CI)(M)`, no `/T` |

- **One ledger owns every revoke and the profile** (guarded by a lock file, in the owner-only folder). Record, then grant. Each path lists its live holders (slot locks still held, across processes). Grants are (re)applied additively at every start, which repairs an updated file. A path is revoked only when no live holder lists it; the profile is deleted only when no server is live. This covers every revoke place: normal stop, failed start, partial-launch cleanup, egress halt, start-time reconcile (acts only on dead holders and old-version paths) and rollback. After the last release: remove dead `.sock`, revoke, recursive check.
- **Unresolved revoke blocks launch (fix 3):** before any grant or process creation, every launch reconciles all grants held only by dead holders and verifies their removal. A failed revoke, an unreadable ACL, or an unreadable or corrupt ledger means `MSG-MOD-11`, no server, an audit record, and the ledger entry is **kept** (the profile is kept too) until a later verified revoke. Recording a leak is not containment.
- **Renamed objects (fix 5):** a rename keeps the ACE. The ledger records each granted object's path **and file ID** (volume serial + file ID, every file in the runtime tree). One function `prepare_for_file_change()` stops all holders, revokes and verifies; it is the required first step of update, repair, runtime/model folder change, staging prune and rollback, and on failure nothing is moved or replaced. A running server is never left granted on a path being swapped. If a recorded path is missing or has another file ID (renamed outside the app, or after a crash), find the object by ID (`OpenFileById`), revoke it where it now is and verify; an ID that no longer exists means the object was deleted; anything else is an unresolved revoke (fix 3). `BACKLOG.md`: the G10 updater must call this function.
- **Job (e):** `ActiveProcessLimit=1`, kill-on-close. **Membership is effective at creation** (fix 4): the job is created and limited first, then passed in the process attribute list (`PROC_THREAD_ATTRIBUTE_JOB_LIST`, attribute count 3) to `CreateProcessW`; the job handle is not inherited. This replaces G6's create-then-assign, so a parent dying just after creation leaves no suspended worker; the ledger (written before any grant) restores permissions at the next start. If S0b(viii) shows the two attributes cannot be combined: HOLD, and PM approves an independent recovery design.
- **Fail closed (f):** any failure in binary check, folder, ACL, profile, launch, job or health means no local model, no TCP, no unconfined `Popen`. New `MSG-MOD-11`: "The local AI model could not be started in its protected sandbox ({reason}), so it was not started. Check Settings > Model or ask your administrator." `MSG-MOD-12`: "The local AI socket folder path is too long ({length} of {limit} bytes). Choose a shorter folder in Settings > Model." `MSG-MOD-13` is the location refusal (above). `MSG-OFF-05` (failed answer) and `MSG-DOC-12` (document worker) do not fit. Admin record: audit `model_refusal` / `MSG-MOD-11`, scrubbed reason.
- **Executable allow-list (g, ruling Q2):** the only file that may execute from the staged `llama_cpp` folder is `llama-server.exe`, checked by hash. `verify_manifest` and staging refuse any other executable (extensions listed in `g1_config.yaml`: `.exe .com .scr .bat .cmd .ps1`), in any subfolder. The 21 other `.exe` files (including `llama-connect.exe`, `ggml-rpc-server.exe`, `llama.exe`) are pruned; expected tree `file_count` 52 -> 31. `llama-server.exe` is only 10 KB and the code is in DLLs, so `LlamaServerProcess.start()` checks the exe hash **and the whole tree hash and allow-list** before every launch, not only at proof time. The package (G10) takes the same list.
- **Flags:** add `--connect`, `--rpc`, `--service-sock` and any MCP/tool proxy flag found by S0b(v) to `llama_forbidden_flags` (`--model-url`, `-hf*` are there). `=value` forms are stripped too; `LLAMA_ARG_*` is already removed from the env.
- **Settings (i):** `config.schema.yaml` + `default.yaml`; every key has `type`, `default`, `admin_label`, `description`, `help`, `recommended`, `screen`, `group`, `tier`: `model.local_socket_dir` (blank = automatic); `model.local_runtime_dir` (blank = bundled); `model.local_isolation` (enum, `allowed: [appcontainer_uds]`, locked, no off switch); `model.local_start_timeout_sec` (with range; no start timeout key exists today). OS constants go in `g1_config.yaml`. Manual + glossary (AppContainer, socket file, sandbox, user-server warning) in `PROJECT_HQ/WORK_ORDERS/G9-MANUAL-DRAFT.md`.
- **Speed (h):** `proofs/prove_g9_s1n_speed.py`. Quiet PC, no other lane; same binary, model, prompt, seed, threads; 1 warm-up discarded, then 5 runs each, current TCP vs container. TTFT, tokens/s (median, min, max), start time, peak memory in `PROJECT_HQ/WORK_ORDERS/G9-S1N-SPEED.md`. Probe timings are not this measurement. No target change.
- **Records (j):** `07_DECISIONS_LOG.md` entry `D-G9-S1N`. `BACKLOG.md` G10 items: on a real company PC, standard user: policy/antivirus allows the container, install and data paths work, long/non-English user name, ACL undo, UDP to a LAN trap not delivered, speed, grant/revoke in the company install and model locations (`WRITE_DAC`), package-group entries on company data folders, updater calls `prepare_for_file_change()`.

## 2. Files
- New: `autorag/engine/{uds_http,llm_sandbox}.py`, `autorag/proofs/prove_g9_s1n_speed.py`, the tests below (`test_g9_s1n_{location,roots,recovery}.py` included).
- Change: `engine/{model_adapter,appcontainer_worker,egress_guard,win_owner}.py`; `tools/manifest.py`; `config/g1_config.yaml`; `manifests/{offline_manifest.json,manifest_anchor.sha256}`; `proofs/prove_g1_{model_swap,vertical_slice}.py`; `tests/test_g9_llama_child.py`.
- Kit (back up to `_backup_before_G9/` first): `config/{config.schema.yaml,default.yaml,strings.en.yaml}`; `build_v64_bundle.py --check` only, then restamp.
- HQ: `07_DECISIONS_LOG.md`, `BACKLOG.md`, `WORK_ORDERS/G9-MANUAL-DRAFT.md`, `WORK_ORDERS/G9-S1N-SPEED.md`.
- Outside git: prune `autorag_staging/llama_cpp` (keep a full copy of the folder first).

## 3. Tests (each must go red when its protection is removed; show the mutation run)
| Test (`autorag/tests/test_g9_s1n_*`) | Protection removed |
|---|---|
| `transport::test_streaming_cancel_deadline_over_uds` (S0 repeated as product test, chat endpoint, real server), `::test_no_tcp_connect_or_listener_and_allowlists_empty` | UDS transport replaced by TCP |
| `transport::test_halted_guard_and_redirect_refused` | guard hooks on UDS |
| `transport::test_path_guard_refuses_escape_link_file_and_long` | each path-guard rule |
| `socket::test_stale_sock_removed_then_starts`, `::test_live_server_sock_not_removed`, `::test_non_socket_never_deleted` | cleanup; lock/probe; reparse-tag check |
| `socket::test_too_long_path_message`, `::test_override_overlapping_data_dir_refused` | length; overlap |
| `acl::test_dir_ace_inherits_owner_only` | `(OI)(CI)` flags |
| `acl::test_exact_grants_and_present_after_grant` (positive control) | grant set; blind checker |
| `acl::test_ledger_written_before_grant`, `::test_crash_then_start_repairs`, `::test_updated_file_regranted`, `::test_teardown_recursive_no_sid_left` | record order; reconcile; re-apply; revoke |
| `acl::test_stop_one_keeps_other`, `::test_failed_second_start_keeps_first`, `::test_second_start_does_not_revoke_first` | ledger ownership of revoke and profile |
| `container::test_inside_no_tcp_no_vault_db_backup` (with outside positive control) | container attribute, zero capabilities, grant scope |
| `container::test_second_process_refused`, `::test_env_is_clean_in_child` | job limit; explicit env |
| `failclosed::test_each_step_failure_no_unconfined_start`, `::test_message_and_audit` | fail-closed; message/audit |
| `flags::test_connect_rpc_servicesock_url_hf_stripped` | flag list |
| `flags::test_extra_executable_refused_by_manifest_and_start`, `::test_changed_exe_or_dll_refused_at_start` | allow-list; launch-time hashes |
| `location::test_no_write_dac_refused_with_fix_message` (owner-rights ACE removes `WRITE_DAC`, so it also works on an admin CI runner), `::test_network_or_removable_drive_refused` | `WRITE_DAC` preflight; drive check (fix 1) |
| `roots::test_all_app_packages_readable_sentinel_refuses_start` (explicit and inherited), `::test_null_or_unreadable_dacl_refuses` | protected-root ACL check (fix 2) |
| `recovery::test_failed_revoke_then_restart_refused_and_ledger_kept` | launch block; record kept (fix 3) |
| `recovery::test_parent_killed_after_create_leaves_no_process_and_acl_recoverable` (helper parent exits right after process creation; then zero survivors, restart revokes) | membership at creation (fix 4) |
| `recovery::test_rename_to_backup_then_replace_leaves_no_sid_in_either`, `::test_external_rename_recovered_by_file_id_or_refused` | stop-and-verify before change; file-ID tracking (fix 5) |
| `settings::test_schema_metadata_and_locked_isolation`, `::test_user_server_warning_text`, `::test_engine_default_same_in_schema_and_default_yaml` | metadata; lock; warning; one switch |

Windows tests must not skip silently on Windows: a skip fails the gate.

## 4. Gates
1. S0: passed (probe), repeated as a product test. S0b (i)-(ix) passes before the rest of the build. 2. Green locally: new tests, `test_g9_llama_child`, `test_model_adapter`, `test_g9_{deadline,canary,egress,auth_store}`, `test_egress_and_audit`, `test_manifest`, `test_vertical_slice`, and G6 `test_g6_worker_launch` + `test_g6_incontainer_probes`; full suite green on the private Windows CI runner. 3. Mutation evidence for every row. 4. Real pinned server + model: chat, model swap, cancel, restart after kill, no listening TCP port, no SID left. 5. Speed recorded. 6. `check_kit`, `--check`, literal scan, core purity green. 7. Two auditors + challenger, at least one non-Claude if a Claude builds; then PM.

## 5. Risks and HOLD routes
| Risk | Route |
|---|---|
| Product test cannot reproduce S0 | HOLD; contingency relay (§0) as a new plan |
| Company-managed folders give no `WRITE_DAC`, or data folders carry package-group entries | refused with fix message; admin moves files or fixes permissions; if the intended layout itself fails S0b(vi): HOLD |
| Tree-wide ACL checks on large data or backup folders slow the start | measured in (h); HOLD if above the start timeout; never skip the check |
| S0b fails, or CI runner / company PC blocks AppContainer | HOLD; stays fail-closed; `company_model_api` still usable; G10 decides |
| Non-ASCII socket path rejected by server | admin override to ASCII folder; G10 item |
| `icacls` prints a name, not the SID, so checks pass blindly (the probe's "no SID left" had no positive control) | positive control; if red, compare ACEs via `win_owner.read_acl` |
| Tree hash at each start, recursive ACL, or container slows use | record, PM decides |
| Pruned executable turns out to be needed | gate 4 real run; only executables are pruned |
| Residual: inside, UDP `sendto` returns success and a raw ICMP socket can be created | LAN trap got nothing; internet delivery not provable offline; in decision log; watchdog stays |
| Same Windows user can still connect to the socket | no worse than loopback TCP today |

## 6. Rollback
First `prepare_for_file_change()` (stop all, revoke, verify; if it fails, do not move or replace anything), then delete the AppContainer profile. Revert the S1-N commits and restore kit files from backup. `autorag_staging` is git-ignored, so reverting does not bring back the 21 executables: restore the saved folder copy, or re-extract the pinned `llama-b13269-bin-win-cpu-x64.zip`, then verify against the pre-S1-N manifest and anchor. No data migration. No runtime off switch.

## 7. Out of scope
`company_model_api`; sandboxing a user-supplied server; changing the engine default (owner); document worker behaviour beyond the three parameters; LPAC; firewall, admin, ETW, pktmon; rewriting G0 TCP proofs (`prove_llm_loopback.py`, `prove_zero_egress.py`: they keep passing through `verify_manifest`, and are not evidence for the sandbox); shared-PC modes; speed targets; G10 itself.

## 8. Open questions
- Owner (Q1): keep `openai_compatible_local` as default (no sandbox out of the box, warning shown) or switch to bundled?
- PM: the intended install layout is not fixed yet (G10 packaging). Recommend user-owned `%LOCALAPPDATA%\AutoRAG\{app,models}`; S0b(vi) tests that.
- PM: fixes 3 and 5 also apply to the G6 document worker's grants. S1-N changes only its job creation; recommend a G6 backlog item for the rest.

## 9. Neon findings on v1
| # | Finding | Answer |
|---|---|---|
| 1 blocker | Q2/Q3 not in body | fixed: §0, §1 (g), §2 |
| 2 blocker | G6 teardown and reconcile break model swap | fixed: §1 Launch, ledger rule; three `acl` tests |
| 3 major | folder ACL not inheritable | fixed: §1 Folder; `win_owner` in §2; S0b(iii) |
| 4 major | POSIX type check on NTFS | fixed: §1 Socket check; S0b(ii) |
| 5 minor | schema metadata; timeout hedge | fixed: §1 Settings |
| 6 minor | paths; `audit_store` | fixed: §1 Adapter, §1 Speed, §2 |
| 7 minor | path guard; client hooks; allowlist asserts | fixed: §1 Path guard, Adapter; §3 |
| 8 minor | rollback of pruned binaries | fixed: §6 |
| 9 minor | G6 tests in gate 2 | fixed: §4 |
| Q1 note | default install unsandboxed | agreed; owner decision, §0 |
| Run requests | S0 extras; flag audit | client stack: S0 passed; the rest is S0b(i)-(v) |

## 10. GPT Astra challenge on v2 (GO-WITH-FIXES)
| # | Fix | Answer |
|---|---|---|
| 1 | standard-user `WRITE_DAC` | fixed: §1 Approved location; S0b(vi); `location` tests |
| 2 | `ALL APPLICATION PACKAGES` | fixed: §1 Protected data roots; S0b(vii); `roots` tests |
| 3 | failed revoke, renewed access | fixed: §1 Unresolved revoke; `recovery` test |
| 4 | pre-job crash window | fixed: §1 Job; S0b(viii); `recovery` test |
| 5 | renamed objects keep grants | fixed: §1 Renamed objects, §6; S0b(ix); `recovery` tests |
| Run requests | four acceptance cases | added to S0b (vi)-(ix), HOLD |
