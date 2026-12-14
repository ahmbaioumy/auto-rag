# v6.2 skill census and gap audit

Audited the 22 inherited `SKILL.md` files in the package by reading their front-matter descriptions and first-level scope headings, then compared that scope with Q27–Q28 build-time needs. This is a scope/fit audit, not evidence every skill was invoked or every instruction was line-by-line verified. All 22 remain intact. The targeted gap is build-time independent review orchestration; `autorag-team` is the 23rd skill, manual-only, with model auto-invocation disabled.

| Inherited skill | Observed scope | Fit to v6.2 team process / disposition |
|---|---|---|
| `audit-checklist` | Audit checklist | Reuse for task-level completion; does not establish independent auditor identity. |
| `cc-wfm-domain` | Contact center and WFM domain | Reuse only on CC/WFM pack work; not a general project-manager role. |
| `config-first` | Config first | Reuse for product settings; does not govern Claude agent/team settings, which stay owner-controlled. |
| `core-reuse-benchmark` | Core reuse and benchmark workflow | Mandatory for core/reuse work; evidence of component tests still required. |
| `desktop-cross-platform` | Desktop app, macOS and Windows | Reuse for packaging/OS gates; no proof of admin-free operation by itself. |
| `diagnosis-engine` | Diagnosis engine | Conditional for diagnostic product features; not an orchestration capability. |
| `domain-pack-contract` | Domain pack contract | Reuse for pack lifecycle and compatibility. |
| `evaluation` | Evaluation | Reuse for holdouts, metrics and gates; independent scoring still needed. |
| `generic-core-boundary` | Generic core boundary | Reuse to decide core/connector/pack/config placement. |
| `knowledge-lifecycle` | Knowledge lifecycle | Reuse for refresh/version/rollback and freshness tasks. |
| `local-llm-ops` | Local LLM operations | Reuse for model adapter/resource work; does not authorize model downloads or remote calls. |
| `non-tech-ux` | Non-technical UX | Reuse for UI tasks; simulated walkthrough is not real user research. |
| `plugin-security` | Plugin security | Reuse for plugin trust boundary; dependency provenance/license review also needed. |
| `prd-guardian` | PRD guardian | Reuse for scope and traceability; Q27/Q28 are newer controlling decisions. |
| `rag-pipeline` | RAG pipeline | Reuse for ingestion/retrieval/citations; each engine choice needs benchmark evidence. |
| `security-baseline` | Security baseline | Reuse for product security; committee independence and reviewer identity are separate. |
| `semantic-layer` | Semantic layer / Auto-Builder | Reuse for schema/metric meaning inference and verification. |
| `semantic-query-planner` | Semantic query planner | Reuse for grain, joins and safe plans; do not treat generated SQL as safe by default. |
| `sqlserver-readonly` | SQL Server, read-only | Mandatory for SQL Server source work; actual driver/DB test remains a gate. |
| `test-golden` | Golden testing | Reuse for golden tests; validator must be separate from worker. |
| `web-reader-local` | Web Reader (local network only) | Only if a later owner-approved import scope requires it; strict offline remains default. |
| `work-protocol` | Work protocol | Reuse for task cycle; does not provide multi-reviewer consensus record or prevent same-context votes. |

## Gap response and limitations

The new `autorag-team` skill and role contracts add need/value first, local/public reuse search, security/supply-chain/offline review, distinct reviewers, hash-bound unanimity, single-worker authorization, independent validator, read-only auditor, challenger, labeled client proxy, area manager and PM-last sequence. `tools/check_review_record.py` checks record shape/order; it cannot prove a context is cognitively independent, validate licenses or test application behavior. `.claude/agents/senior-rag-auditor.md` had `Bash, Write` despite saying read-only by default; v6.2 removes those tools. Other inherited agent permissions and legacy product constraints must be checked before actual role invocation; v6.2 role files are specialized and do not rewrite the historical product requirements.
