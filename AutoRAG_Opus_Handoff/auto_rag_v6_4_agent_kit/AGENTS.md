# Agent entrypoint for the v6.4 kit

Before implementation, read `00_OPUS_HANDOFF.md`, then `CLAUDE.md`, `CONTEXT.md`, `AutoRAG_Agent_Skills.md`, `AutoRAG_Preimplementation_Reference.md`, and `AutoRAG_Knowledge_Layer_Refresh_Research.md`, then the active inner `CX_Knowledge_Assistant_Build_Kit/CLAUDE.md`, `docs/V6_3_START_HERE.md` (active G0–G10 guide; inherited filename), `audit/V6_3_READINESS_REPORT.md` (inherited evidence), and `docs/V6_SKILL_INVOCATION_MATRIX.md`. Follow the current owner choices, existing work-order review protocol, and session usage/tool limits.

Use skills as task instructions; verify their trigger, body, files, and outputs. The available agent profiles, tool connectors, and skills have different roles. Do not assume a skill provides a missing tool or authorization. Keep work within the user’s requested scope and use the existing G0–G10 gates. No real source, production endpoint, package install, remote skill, or external write is authorized by this kit.

For file changes update `CONTEXT.md`, then rebuild with `python build_v64_bundle.py`; this regenerates `INDEX.md` and `MANIFEST.sha256` and tests the clean ZIP. Use `python build_v64_bundle.py --check` to detect drift without writing.
