# Active inner kit instructions

Before the normal implementation reading order, read the release stamp at [`../00_OPUS_HANDOFF.md`](../00_OPUS_HANDOFF.md); it defines the final archive verification command, release limitations and G0-first handoff.

For knowledge-layer, retrieval, or refresh work, read [`AutoRAG_Knowledge_Layer_Refresh_Research.md`](AutoRAG_Knowledge_Layer_Refresh_Research.md) first. This is the newest dated research delta; proposed thresholds are not existing owner-approved defaults and upstream links require version/license re-verification before reuse.

Before implementation, read `CLAUDE.md`, `CONTEXT.md`, `AutoRAG_Agent_Skills.md`, `AutoRAG_Preimplementation_Reference.md`, `AutoRAG_Knowledge_Layer_Refresh_Research.md`, `docs/V6_3_START_HERE.md`, `audit/V6_3_READINESS_REPORT.md`, `audit/V6_3_GATE_MODULE_CROSSWALK.md`, and `docs/V6_SKILL_INVOCATION_MATRIX.md`. Read and apply the specific `SKILL.md` files selected by the matrix. Follow owner decisions, current session rules, and work-order authorization; a profile or skill does not grant permissions.

Keep the distinction between documentation, synthetic proof, and actual runtime behavior. Do not connect a live company source, install or download anything, use networked skills, or publish/write externally unless the user expressly authorizes that action. The product’s default is local processing and mediated read-only evidence.

After any file change, update this `CONTEXT.md` and the outer context, then run `python ../build_v64_bundle.py` from the outer package root (preferred: `cd ..; python build_v64_bundle.py`). This regenerates the complete outer index and manifest and verifies a clean ZIP. `python build_v64_bundle.py --check` detects stale content without writing.
