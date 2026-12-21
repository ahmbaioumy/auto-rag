Reuse: `autorag/engine/knowledge_store.py` `KnowledgeStore.publish` / generation watermarks for atomic generation publication.
Reuse: existing reader generation pinning and store recovery; retain the G3 commit lock and audit transaction.
Reuse: existing G3 real-kill harness and recovery proof patterns for S-B crash boundaries.
Reuse: `knowledge_resolve.py` pinned reader contract, `sensitive.py` masking, `audit.py` audit chain.
Reuse: `sql_connector.py` read-only connector; `egress_guard.py` process/network guard.
No vendoring or new dependency is expected; S0 adds types and synthetic expectations only.
