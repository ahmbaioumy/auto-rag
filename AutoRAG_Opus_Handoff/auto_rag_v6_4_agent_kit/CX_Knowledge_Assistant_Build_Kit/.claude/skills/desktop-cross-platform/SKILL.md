---
name: desktop-cross-platform
description: "Use when evaluating or packaging the AutoRAG local-PC proof of concept, Windows portability, local UI or offline startup."
---

# Portable local-PC proof and platform evaluation

Use for a scoped POC UI, launcher, or release-package task. The owner’s current target is a standard-user, single-PC portable POC with a simple English UI and local model connection; enterprise central browser/LAN hosting is a later gated target. The selected implementation stack remains a design decision until its reuse, license, offline, and compatibility evidence is recorded. This skill supersedes the inherited shared-folder/PySide6 assumption in the v6.3 source.

1. Read the current product requirements, config, reuse notes, security baseline, local-model operations, and preimplementation source trace. Do not add a bundled model, require an install/admin/service/network change, or assume a shared folder.
2. Identify the exact supported OS/build/runtime and any native components. Verify licenses, executable provenance, checksums, updates, model endpoint behavior, and dependency closure. Use the existing ready code where it fits; record a gap before glue.
3. In a disposable clean copy and standard-user account, test first launch, local connection/test flow, clear failure when model/source is unavailable, exit/relaunch, and offline operation after approved artifacts are present. Capture all egress attempts or verify with the approved no-network test.
4. Check path handling, Unicode/Arabic business data rendering, keyboard operation, logs without secrets, application data location, backup/rollback, and removal without administrator privileges. Treat a browser mock or desktop screen as a design test, not evidence that a product exists.
5. Report exact environment, source/build hash, command, pass/fail, measured startup and task timing, omitted platform conditions, and rollback path. Do not claim macOS, Windows, LAN, no-admin, or offline support from a single platform run.

**Positive trigger:** “Package the approved local POC so a standard Windows user can launch it offline and record the exact clean-copy checks.”  
**Near-miss:** “Rename a button in a static browser mockup” routes to `non-tech-ux`; it does not invoke packaging assumptions.  
**Expected evidence:** clean standard-user launch log, artifact hashes, egress/dependency status, error/recovery result, and explicitly bounded OS claims.
