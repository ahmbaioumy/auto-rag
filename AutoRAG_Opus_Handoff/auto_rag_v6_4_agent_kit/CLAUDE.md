# v6.4 controlling entrypoint

**Before implementation:** read [00_OPUS_HANDOFF.md](00_OPUS_HANDOFF.md), [AGENTS.md](AGENTS.md), [CONTEXT.md](CONTEXT.md), [AutoRAG AI Agent Skills Guide](AutoRAG_Agent_Skills.md), [Preimplementation Reference](AutoRAG_Preimplementation_Reference.md), [Knowledge-Layer Refresh Research](AutoRAG_Knowledge_Layer_Refresh_Research.md), the inner [CLAUDE.md](CX_Knowledge_Assistant_Build_Kit/CLAUDE.md), active [G0–G10 start guide](CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md), inherited [readiness evidence](CX_Knowledge_Assistant_Build_Kit/audit/V6_3_READINESS_REPORT.md), [skill invocation matrix](CX_Knowledge_Assistant_Build_Kit/docs/V6_SKILL_INVOCATION_MATRIX.md), and the work-order schema/checker used for the task.

Use the existing 13 agent profiles and 23 project skills as a reference set; inspect each invoked `SKILL.md`. The AI skills guide is the competency/verification map. It does not grant tools, permissions, network access, or prove that a skill ran. MCP/tool integration is distinct from an instruction skill. `autorag-team` remains explicit/manual-only.

For a real work order, follow the project’s current owner decisions and G0–G10 evidence gates. Confirm user need/value/no-build, inspect existing assets, research reusable components, and verify provenance/license/security/offline fit before any worker. Get the configured independent reviewers’ unanimous decision on the same frozen scope, then record the existing authorized PM handoff. Use one worker, independent validator, read-only auditor, challenger, labeled client proxy, area manager, and PM last. Do not self-vote or claim simulated acceptance is real client evidence. The kit is build-time planning material and does not itself implement a connector or authorize source access.

This repository does not install or fetch external skills, models, tools, or dependencies. Follow the session’s usage gate and tool permissions; never expose private data to public research. To regenerate the archive, run `python build_v64_bundle.py` from this outer directory; run `python build_v64_bundle.py --check` to detect stale generated inventory/hashes.

## Retained v6.3 outer CLAUDE.md

The section below is preserved as source history. The controlling v6.4 directions above take precedence.

---

# Auto-RAG v6.3 package entrypoint

Open `CX_Knowledge_Assistant_Build_Kit/CLAUDE.md` and `CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md` first. These lead to the frozen external checklist, v6.2 evidence ledger, upstream project research, and owner overlay. The product runtime is not included or implemented; preserve the explicit artifact-vs-runtime distinction.

The v6.3-specific references and `build_v63_bundle.py` mentioned in the retained block below are historical source instructions; they are not active in this v6.4 package. Use the active v6.4 G0–G10 start guide, `build_v64_bundle.py`, and the release check in `00_OPUS_HANDOFF.md`.

Do not treat a JSON checker result as authorization, proof of independent reviewer identity, product security, client value, or gate acceptance. For every worker, require the explicit PM-authorized handoff record and separate positive/negative tests under the existing user permission policy. The global role instructions and mandatory five-hour/weekly usage gate remain in force.
