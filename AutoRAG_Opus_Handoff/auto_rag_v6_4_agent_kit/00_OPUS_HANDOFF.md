# 00 · Opus engineering handoff

> **Auto-RAG 6.4 Research Refresh · OPUS-20261214-R1 · APPROVED FOR OPUS ENGINEERING HANDOFF — start G0**  
> **Date:** 14 December 2026  
> **Review basis:** manager Codex review based on independent fixture/package audit.

This is a release stamp for handing the v6.4 research-refresh kit to Opus for engineering planning. It is not a cryptographic certification, blanket work order, security approval, production authorization, owner/pilot acceptance, or claim that the Auto-RAG application has been built.

## Verify and open the kit

1. In PowerShell, verify the ZIP against its adjacent sidecar:

   ```powershell
   $expected = (Get-Content .\AutoRAG_v6.4_Agent_Kit.zip.sha256).Split()[0].ToLowerInvariant()
   $actual = (Get-FileHash .\AutoRAG_v6.4_Agent_Kit.zip -Algorithm SHA256).Hash.ToLowerInvariant()
   if ($actual -ne $expected) { throw "ZIP SHA-256 mismatch: $actual" }
   ```

2. Make a fresh extraction directory, put the verified ZIP inside it, and extract the archive contents into that same directory. This keeps the ZIP beside `auto_rag_v6_4_agent_kit/`, which the checker requires as its sibling archive:

   ```powershell
   $extract = Join-Path (Get-Location) 'opus_extract'
   New-Item -ItemType Directory -Path $extract | Out-Null
   Copy-Item -LiteralPath .\AutoRAG_v6.4_Agent_Kit.zip -Destination $extract
   Expand-Archive -LiteralPath (Join-Path $extract 'AutoRAG_v6.4_Agent_Kit.zip') -DestinationPath $extract
   Set-Location (Join-Path $extract 'auto_rag_v6_4_agent_kit')
   python build_v64_bundle.py --check
   ```

   The expected layout is `opus_extract\AutoRAG_v6.4_Agent_Kit.zip` beside `opus_extract\auto_rag_v6_4_agent_kit\`; do not extract into an extra nested folder. `--check` must report a clean index, manifest, links and exact sibling ZIP inventory. The release builder and fixture suite were already run when this handoff ZIP was assembled; do not rebuild the release just to pass the recipient check. Use `auto_rag_v6_4_agent_kit/` as the package root; for implementation work, set the working directory to `CX_Knowledge_Assistant_Build_Kit/`.
3. Read, in order: this handoff, `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md`, `AutoRAG_Agent_Skills.md`, `AutoRAG_Preimplementation_Reference.md`, `AutoRAG_Knowledge_Layer_Refresh_Research.md`, then the active inner `CLAUDE.md`, G0–G10 start guide at `docs/V6_3_START_HERE.md` (inherited filename), readiness evidence, module crosswalk and `docs/V6_SKILL_INVOCATION_MATRIX.md`.
4. Use `/autorag-team` only for the explicitly requested build-time workflow from the inner project working directory. It organizes reviews and evidence; it does not authorize source access, installs, external writes, product runtime or production work.

## Scope and instruction precedence

The app is the local connector among user-supplied interchangeable local model(s), a per-company knowledge layer, and the company’s existing DBs/files. It mediates evidence and authorized read-only SQL; it does not train models, force source migration, hand DB credentials to models, or send runtime data to online AI.

Preserve the binding owner choices Q01–Q28 and latest Q26a/b. Q26a defines the connector boundary. Q26b defines current-source semantics: authorized live read for “latest,” fresh source and ACL version checks, insert/update/delete/schema/ACL invalidation, atomic refresh, idempotent replay and rollback; stale, partial or offline “latest” fails closed. The latest direction requires built-in per-source scheduled refresh and administrator setup/build. Do not drop that requirement or infer a scheduler is implemented: v6.4 config/fixtures do not demonstrate one. A closed app cannot run an in-process scheduler; any per-user OS task requires explicit consent and target-device verification, or use an authorized always-on host. Never report success without a recorded watermark/run result.

Current session and owner instructions take precedence. Existing owner decisions do not require a new owner approval; the established evidence/review protocol still applies to each implementation work order. Historical v6.1–v6.3 assets and names remain in the kit as inherited evidence, not competing current instructions. This v6.4 package’s active G0–G10 guide is the sole stage sequence. There are no fixed dates.

## Start at G0

Opus begins by creating one real, bounded G0 work order with the user need, baseline, measurable value, no-build option, target host, supported local tools, current reusable assets, license/offline/zero-install checks, security risks, exact tests and evidence paths. Run the clean package checks before proposing any product change. Keep artifacts, synthetic fixture evidence and future runtime claims distinct.

After G0 prework is complete, follow the existing independent review procedure: 2–4 separate reviewer contexts challenge the same frozen scope (technical/reuse, security/offline, and client value at minimum). Resolve dissent or hold/rework/no-build. The PM must then record the authorized single-worker handoff before any code work. No worker starts before that explicit handoff; the validation, read-only auditor, independent challenger, clearly labeled client proxy, area manager and PM-last sequence remains in force. Do not imply a simulated client is a real customer.

Proceed only through the G0–G10 evidence gates: G0 environment/dependencies; G1 local model and DB connectors; G2 data discovery; G3 company knowledge layer; G4 QA answers; G5 refresh; G6 documents/hybrid retrieval; G7 speed and accuracy; G8 simple English UI; G9 security/scaling; G10 portable package and controlled pilot. A gate recommendation never proves a later gate.

## Copy/paste prompt for Opus

```text
You are receiving Auto-RAG 6.4 Research Refresh package OPUS-20261214-R1. First read 00_OPUS_HANDOFF.md, then follow its required-reading order and active instruction precedence. Verify the archive SHA-256 sidecar. Create an empty `opus_extract`, copy `AutoRAG_v6.4_Agent_Kit.zip` into it, extract that copy directly into the same `opus_extract` directory (so the ZIP is a sibling of `auto_rag_v6_4_agent_kit/`), then run `python build_v64_bundle.py --check` from `opus_extract/auto_rag_v6_4_agent_kit/`. Do not use an extra enclosing extraction level or rebuild the release to satisfy the recipient check. Set the implementation working directory to `CX_Knowledge_Assistant_Build_Kit/`. Start at G0 with one bounded work order for the user’s local connector: existing local model(s) ↔ company knowledge layer ↔ existing read-only DBs/files. Inspect current assets and reuse before proposing any code. Keep all runtime data local; the model never gets source credentials. Preserve live authorized “latest” reads, fail-closed stale/partial/offline behavior, immediate ACL revocation, and required per-source scheduled refresh with visible run/watermark status. Do not invent auto-accepted joins or domain meaning: auto-verify what evidence supports and ask the administrator only for material unresolved ambiguity or optional correction. Complete G0 prework and independent 2–4-context committee challenge, resolve dissent, then require the established PM-authorized single-worker handoff before implementation. Invoke `/autorag-team` only if requested. Do not claim product runtime, SQL Server, model, scheduler, packaging, user or pilot behavior until independently tested at the matching gate. Keep no-build, security, quality, freshness and measured latency evidence explicit.
```

## Audit scope and limits

This release contains 13 agent profiles, 23 reusable skill packages, 18 module rows, 20 external-derived audit checks and G0–G10. The underlying source kit’s structural and fixture checks cover agent/skill metadata, review records, readiness links, 26 SQL fixture examples across base/renamed variants, metric/grain and freshness controls, and upstream-regression cases; the clean final bundle reruns those checks. This validates the planning package and synthetic fixtures only.

The independent review noted 16 optional record fields not exercised by the static checks. PyYAML parses the current package’s simple metadata in this environment; the kit’s project validator intentionally supports only a small field subset and is not a full Agent Skills / Claude Code validator. The final package has no live model run, SQL Server integration, scheduled task on the user’s device, real company corpus, runtime ACL/load test, live agent-team session, or pilot. Those remain explicit G0–G10 work and evidence.

The preserved empirical benchmark is a synthetic in-memory SQLite comparison (50,000 synthetic sales rows, 20,000 text rows; 80 timings per metric). It is not SQL Server, disk, neural search, model time-to-first-answer, production throughput or capacity. The research refresh reports all three measured runs and caveats. The new per-gate sample counts and numeric values are clearly labeled proposals, except where explicitly identified as inherited historical spike targets.
