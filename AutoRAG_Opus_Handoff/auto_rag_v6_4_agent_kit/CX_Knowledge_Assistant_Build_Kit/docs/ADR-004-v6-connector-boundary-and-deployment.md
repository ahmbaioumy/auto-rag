# ADR-004: local connector boundary and deployment modes

**Status:** v6 POC baseline; Q26a/Q26b are binding owner clarifications and the connector/deployment recommendations are accepted for this POC, subject to the existing progressive proof gates in Q19 and the roadmap. No additional owner approval gate is introduced by this ADR.  
**Supersedes for the POC only:** deployment assumptions in ADR-001/002 that require a separately installed service, Docker, LAN listener or system changes. Historic ADRs remain intact; unresolved packaging, credential, driver and performance questions remain proof-gate work.

## Context

The owner's latest clarification (Q26a) defines Auto-RAG as the connector between existing sources, a company-owned independent knowledge layer and user-supplied models. Sources remain in place. A model must not hold direct source credentials. The updated POC must run for a standard user, offline by default, with no installation/admin/services/network/firewall/system changes. The prior v5.6 ZIP has no runtime code to extend, so this ADR is a proposed boundary, not a proven packaging choice.

Q26b adds a committed-source freshness rule: for latest facts, query the authorized source live by default, even between background refreshes. A stale or unvalidated answer cache is not eligible. Expose evidence timestamp/version; verify source and ACL watermarks. Refresh must detect inserts/updates/deletes/schema/ACL changes, stage atomically, support idempotent replay, and retain the prior verified version on failure. When offline/partial source makes freshness unknowable, fail closed for “latest.” Change tracking is opt-in; snapshot-based read-only reconciliation is the fallback and does not need source admin privileges.

## Decision

Use one local process with explicit modules and capability interfaces. It reads source metadata/data with a least-privilege read-only identity, filters and minimizes permitted data, builds a versioned local knowledge layer, and sends only a bounded authorized prompt to the chosen local model adapter. The model adapter cannot reach sources. The POC UI is a browser pointed at loopback; no non-loopback bind is enabled. Prefer OS credential vault integration only if it is available without setup that violates standard-user constraints; otherwise fail closed and document the minimal gap rather than storing secrets in plaintext.

An optional private-LAN or enterprise central-browser deployment is not achieved by changing one configuration value. It requires a separate deployment ADR covering authentication, per-user identity propagation, TLS, firewall/admin ownership, authorization at every path, concurrency, audit, backups, patching and operations. Public website import is explicit, admin-controlled, on-demand, allowlisted and returns the app to strict offline mode. No remote AI provider is supported in this product scope.

## Interfaces and trust boundary

`SourceAdapter` returns metadata and bounded rows, not credentials; `live_read(plan, principal) -> FreshEvidence` executes read-only, parameterized, bounded SQL for current facts. `PolicyGate` evaluates principal, source, row/document and column scope before retrieval, cache, model, or export. `KnowledgeBuilder` stores local derived indexes with source hashes, provenance, watermarks and tombstones; `stage_delta()` is invisible until verified atomic commit. `ModelAdapter` accepts only permitted minimized context and returns untrusted text/structured candidates; it cannot call tools or open source connections. `Verifier` independently re-evaluates formulas/SQL invariants and decides whether a result is publishable. `AnswerRenderer` only reveals citations permitted to the current principal. Cache entries must bind to source and ACL versions; “latest” answers bypass cache unless freshness is revalidated against the source.

## Consequences / open proof items

This minimizes services and credentials in the POC and permits selective model swaps. It does not yet prove Windows packaging, no-admin browser launch, keychain availability, SQL driver bundling, process isolation, parser offline behavior, or performance. The acceptance harness must prove no source writes, no model credential exposure, local-only egress behavior, independent model swap, stable knowledge IDs, failed-refresh rollback and source immutability. If any constraint cannot be met, report the smallest violation and leave feature unavailable; do not use a workaround or claim portability.

## Q26a acceptance

Reject an adapter if it requests a password, directly connects to a DB, bypasses the policy gate, writes source content, or transmits data to a remote endpoint. A model replacement must preserve source handles, stable metric/entity IDs, local source snapshots and audit provenance. Model-specific embeddings can be selectively rebuilt without altering source records. A source connection test must demonstrate read-only privileges, bounded query behavior and no user-visible credential echo. A failed build keeps the last verified knowledge layer active. A separate writer changes synthetic source rows while the read-only connector sees each latest committed value; a delete and ACL revocation become visible before the next cached answer can be served; connector write attempts are rejected. This is a fixture protocol, not proof of a product engine.
