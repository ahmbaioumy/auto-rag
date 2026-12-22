# WO-G9-S1N — PM STAMP (Opus PM, 2026-12-22)
Plan: WO-G9-S1N-plan-v3.md, commit 0b95449, SHA-256 d3a85aac0b4d3956e851695d853d68a2c7f2ac705eef34cc1eb26a86351555c2.
Reviews: agy Gemini Neon v1 FAIL (9 findings) → v2 PASS (9/9 closed); challenge GPT Astra GO-WITH-FIXES (5 majors) → all 5 fixed in v3 with red-when-removed tests. Author Claude Sonnet; probe agy Helium (S0 PASS: ctypes AF_UNIX → socket(fileno=) → http.client vs llama-server in zero-capability AppContainer, T1–T6).
APPROVED FOR BUILD with these conditions:
1. Build starts only after G6 is merged into g9-build (Q3). Staging prune + offline_manifest/anchor refresh go with that merge.
2. First build step = S0b HOLD gate items (i)–(ix); any failure → stop and report to PM (no workaround). Fix 4 (job at creation) unproven → S0b(viii).
   S0b(x) (Dr.RAG audit 13 — app-private folder redirection): a NEW folder made directly in %LOCALAPPDATA% or %APPDATA% (and most HKCU writes) from inside the Claude desktop app's process tree is a private, redirected copy that only that app sees and that uninstalling it deletes.
   A) The layout proof prints its package identity (GetCurrentPackageFullName) and the final path of every folder it uses (GetFinalPathNameByHandle on an open handle). Package identity present, or "\Packages\" in any final path = "not valid for the install layout".
   B) The layout proof runs OUTSIDE the Claude app's process tree (allowed route: the app's Terminal panel, checked with A first). Standard user, no owner work.
   C) Read-only audit of G1–G6, G9 and the G10 plan: every proof, default or test that creates or relies on folders under %LOCALAPPDATA%/%APPDATA%, HKCU, or Windows vault (keyring) entries — file:line, creates the top folder?, result depends on it? Accepted proofs that depend on it are reported to the top PM, never rewritten quietly.
   D) Product: socket path-length and rights checks use the FINAL path; a redirected folder gives a clear message.
3. Install layout: user-owned %LOCALAPPDATA%\AutoRAG\{app,models} (standard user, OWN-19); other locations refused with MSG-MOD-13 + manual text.
4. Q2: only llama-server.exe executes, by hash, plus whole-folder hash before every launch.
5. Q1 (default model.engine_type) is an OWNER decision (Q26a); default unchanged until the owner decides; plan covers both as one switch. For openai_compatible_local the settings page + manual say "the app cannot stop this server from using the internet"; loopback only; offline proof claimed only for the bundled server.
6. BACKLOG: G6 document worker gets fixes 3 (failed revoke blocks relaunch) and 5 (rename-safe updates) — item BL-G6-S1N-01; updater must call prepare_for_file_change() — G10 item.
7. Company-PC layout proof repeats at G10 (pre-pilot list).
Not authorized: push, CI, gate closure.
