# Bundle agent entrypoint

This bundle's governing product/design kit is `CX_Knowledge_Assistant_Build_Kit/`. Read `CX_Knowledge_Assistant_Build_Kit/CLAUDE.md` first; it is authoritative for the packaged kit and routes to the current v6 owner requirements. Then read, in order:

1. `CX_Knowledge_Assistant_Build_Kit/docs/V6_REQUIREMENTS_TRACEABILITY.md`
2. `CX_Knowledge_Assistant_Build_Kit/docs/V6_ARCHITECTURE_AND_RESEARCH.md`
3. `CX_Knowledge_Assistant_Build_Kit/docs/V6_CONTRADICTION_AND_GAP_REGISTER.md`
4. `CX_Knowledge_Assistant_Build_Kit/docs/V6_ROADMAP_AND_OPEN_GAPS.md`
5. `CX_Knowledge_Assistant_Build_Kit/docs/V6_PROOF_RESULTS.md`

Current boundary Q26a/Q26b: Auto-RAG is the local connector between existing company sources, an independent company knowledge layer, and user-supplied interchangeable local models. Source access is mediated, read-only and permission-filtered; models receive no source credentials. “Latest/current” requires live authorized reads with source/ACL freshness; never reuse stale answers, and fail closed when freshness cannot be proven. No forced source migration, training, or source writes. All v5.6 documents, decisions and spike commands within the kit are historical when they conflict with the v6 overlay. This is a design handoff; the original archive contains no application runtime.
