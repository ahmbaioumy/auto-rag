# Plugin security model

**Status:** specification v3.2 (not implemented). Applies to executable code shipped in domain packs (`domain/packs/<pack>/plugins/`). **Precedence:** ranks below `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md`. Built **when a pack ships code** (architect decision D18); the HMAC-protected approval list (PS-13) is built when profile signing is built, deferred beyond G4.

## 1. The actual security boundary

A "pure function" rule is a coding convention, not an enforcement mechanism. Python cannot be reliably sandboxed inside the same process, so this model does **not** claim to contain malicious code. The real boundary is:

1. **Only approved, hash-pinned plugin code ever runs.** Approval is a product-owner action recorded in the company profile.
2. **Plugins run in a separate worker process**, with a timeout, memory limit, no network (network guard) and no access to credentials. This gives failure isolation and limits damage from bugs. It is not a defence against a deliberately malicious plugin.
3. **Third-party packs are out of scope for the POC.** Running packs not written by this build team requires OS-level isolation (separate user account or container), recorded as a production requirement.

Decision for the POC: **out-of-process worker, first-party plugins only.** In-process execution is rejected because a plugin crash, hang or memory blow-up would take the engine down.

### Trusted first-party vs third-party plugins

| | First-party (POC) | Third-party (not allowed yet) |
| --- | --- | --- |
| Who writes it | This build team, reviewed at a gate | Anyone else |
| Trust basis | Code review + approved hash | Must not be trusted |
| Isolation needed | Fault isolation (this document) | OS-level sandbox: separate low-privilege OS account plus a sandbox profile (macOS) or AppContainer / restricted token (Windows), set up by IT at install |
| Status | Allowed | Refused by the loader until OS isolation exists |

### Worker process restrictions (what the boundary really is)

The worker runs as the **same OS user** as the engine. That user can read the user's files and, on Windows, decrypt that user's DPAPI secrets. The restrictions below make accidents and simple misuse fail; they do not stop deliberately malicious code from the same user. That is why only first-party code runs.

| Area | Restriction |
| --- | --- |
| Process start | New interpreter (`spawn`), isolated mode (`python -I -S -B`): no user site-packages, no environment-based paths, no `.pyc` writes |
| Environment | Cleared; only `LANG` and `TZ` passed. No tokens, paths, proxy settings or secrets |
| Working folder | A new empty folder inside the encrypted temp folder, deleted after the call |
| Inherited handles | None (`close_fds`); no sockets, database connections or files passed in |
| Inputs and outputs | JSON over stdin/stdout only, size-limited; aggregated numbers only, never customer text |
| Credentials | Never passed. The worker has no access to the secrets store API through the engine |
| File system | Python audit hook (PEP 578, installed before plugin import, cannot be removed) blocks `open` for writing anywhere and for reading outside the standard library and the plugin folder |
| Network | Audit hook blocks `socket.*` events; the engine's network guard also applies |
| Processes | Audit hook blocks `subprocess.Popen`, `os.system`, `os.exec*`, `os.fork`, `ctypes` and `importlib` imports of unlisted modules |
| Resources | CPU time, wall-clock timeout and memory limit per call (`resource` on macOS/Linux; job object on Windows) |
| Lifetime | One worker per call or a small pool recycled after N calls; killed on timeout |

## 2. Lifecycle

| Step | What happens | Failure result |
| --- | --- | --- |
| Discovery | The core reads only plugins listed in the pack manifest; files not listed are ignored | Unlisted file: warning in audit log |
| Manifest validation | Each plugin entry has `id`, `kind`, `entry`, `version`, `sha256`, `dependencies`, `timeout_ms`, `memory_mb` | Plugin disabled |
| Dependency declaration | Only packages on the core allow-list (`math`, `statistics`, `fractions`, `decimal`, `dataclasses`, `typing`, `numpy`) | Plugin disabled |
| Static check | AST scan refuses imports or calls outside the allow-list (for example `os`, `sys`, `subprocess`, `socket`, `ctypes`, `importlib`, `open`, `eval`, `exec`, `__import__`) | Plugin disabled. This catches mistakes, not determined attackers |
| Version compatibility | Pack `core_contract` and plugin `version` checked | Plugin disabled |
| Code approval | The plugin version and its hash are recorded on the pack screen as an admin-owned allow-list entry (deferred until a pack ships code, D18; before that, via the allow-list file); the plugin is not loaded until it is listed | Plugin not loaded until listed |
| Integrity check | SHA-256 of each plugin file compared with the approved hash at every engine start and before each worker start | Plugin disabled; red alert |
| Reference tests | Plugin must pass its `SPEC.md` vectors and edge cases before activation | Plugin disabled |
| Execution | Called in a worker process with JSON-serialisable inputs and outputs only; `timeout_ms` and `memory_mb` enforced (resource limits on macOS and Linux, job objects on Windows) | Call fails with a plain message; the answer says the calculation was unavailable |
| Failure isolation | Worker is restarted after any crash or timeout; three failures in ten minutes disable the plugin until an admin re-enables it | Disabled plugin listed on the Health page |
| Audit logging | Every load, approval, hash mismatch, call (plugin id, version, duration, result status) and failure | Audit log |

## 3. Manifest example

```yaml
plugins:
  - id: wfm.erlang_c
    kind: calculation
    version: 1.0.0
    entry: plugins/erlang_c.py:required_agents
    sha256: "<filled at approval>"
    dependencies: [math, fractions]
    timeout_ms: 2000
    memory_mb: 128
```

## 4. Tests (E11 and E14, zero failures)

| ID | Test | Pass when |
| --- | --- | --- |
| PS-01 | Change one byte in an approved plugin | Plugin refused at start; alert raised |
| PS-02 | Plugin that imports `socket` | Rejected by static check |
| PS-03 | Plugin that loops forever | Killed at timeout; engine keeps answering other questions |
| PS-04 | Plugin that allocates more than its memory limit | Worker killed; plain message |
| PS-05 | Plugin crashes three times | Disabled until re-enabled by an admin |
| PS-06 | Plugin file present but not in manifest | Never loaded |
| PS-07 | Plugin output not JSON-serialisable or missing fields | Call fails safely |
| PS-08 | Unapproved plugin version | Not loaded |
| PS-09 | Plugin reads an environment variable holding a test secret | Variable absent in the worker |
| PS-10 | Plugin tries to open a file outside its folder, or to write anywhere | Blocked by the audit hook; call fails safely |
| PS-11 | Plugin tries `subprocess` or `ctypes` | Blocked |
| PS-12 | Third-party pack (not first-party signed) | Refused by the loader |
| PS-13 | Tamper with the approved-hash list itself | Refused: approvals are authenticated (`COMPANY_PROFILE_SPEC.md` §3a) |
