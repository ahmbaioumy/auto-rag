---
name: plugin-security
description: Use when loading, approving or running domain pack plugins.
---

# Plugin security

**Companion installed skills:** `differential-review`, `python-testing-patterns`.  
Source: `docs/PLUGIN_SECURITY_MODEL.md`. Applies whenever a pack ships executable code.

## Isolation & static verification
1. **Boundary:** only approved, hash-pinned, first-party plugin code runs. Same OS user as engine provides fault isolation only; refuse third-party packs until OS-level sandboxing exists.
2. **Manifest & SHA-256 verifier:** load only manifest-listed plugins; verify `sha256`, semver, and allow-listed dependencies before import. HMAC-protected approved-hash list (PS-13) applies when profile signing is built (post-G4, D18).
3. **Static-import denylist:** AST-scan plugin source before load and reject forbidden imports (`os`, `subprocess`, `socket`, `ctypes`, `importlib`, `urllib`, `http`, `pathlib`/`open` writes).

## Out-of-process worker & negative tests
4. **Worker invocation:** run in `python -I -S -B`, cleared env (`LANG`, `TZ` only), empty temp cwd, no inherited handles, JSON in/out, `timeout_ms`, CPU and `memory_mb` limits.
5. **PEP 578 audit-hook negative tests:** test that attempted file writes, reads outside stdlib/plugin folder, sockets, subprocesses, and `ctypes` are blocked and logged.
6. **Failure-disable threshold:** restart on crash, log loads/approvals/hash mismatches/calls/failures, and disable the plugin after repeated failures past the configured threshold.
