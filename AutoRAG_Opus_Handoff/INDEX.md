# Auto-RAG Opus handoff folder

This folder combines the stamped v6.4 kit ZIP and sidecar with an exact extraction of its 230 archive members. It contains the ZIP beside `auto_rag_v6_4_agent_kit/`, so the included read-only `--check` works from the extracted outer package without rebuilding or modifying the release.

## Start here

1. Read [00_OPUS_HANDOFF.md](00_OPUS_HANDOFF.md) and verify the sibling ZIP against `AutoRAG_v6.4_Agent_Kit.zip.sha256`.
2. The exact archive contents are already extracted at [auto_rag_v6_4_agent_kit/](auto_rag_v6_4_agent_kit/). From that folder run `python build_v64_bundle.py --check`.
3. Read [00_START_HERE_OPUS.txt](00_START_HERE_OPUS.txt) for the copy/paste prompt. Implementation working directory is `auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/`.
4. Use the package's [INDEX](auto_rag_v6_4_agent_kit/INDEX.md) and [CONTEXT](auto_rag_v6_4_agent_kit/CONTEXT.md) as the authoritative full inventory and project context.

The ZIP is the handoff artifact. The extracted folder is byte-for-byte its contents; do not add local notes to it before running `--check`. Historical kit archives are intentionally not included.
