**VERDICT: `do_not_start` at commit `62d126c`.** The base is substantially specified, but the start stamp should wait for one governance blocker and the contract corrections below.

Read-only audit only: no edits, commits, tests, scripts, probes, relays, or other models. **PASS below means adequate design coverage, not proven runtime behavior.** N/A means execution belongs to a later gate.

Paths are relative to **I**, the inner kit, unless prefixed `PROJECT_HQ`. Abbreviations: **ACC**, **SEM**, **PUB**, **OFF**, **ENF** = corresponding files in `docs/contracts/`.

## 1. SKILLS APPLIED

All nine requested `SKILL.md` files were read fully.

The installed compliance skill requires “each requirement its own agent”; that workflow was not run because you prohibited relays. The differential skill requires “Always generate comprehensive markdown report file”; your edit prohibition takes precedence, so this report is delivered in chat. See [compliance skill](C:/Users/lenovo/Desktop/Auto_RAG/.claude/skills/spec-to-code-compliance/SKILL.md) and [differential skill](C:/Users/lenovo/Desktop/Auto_RAG/.claude/skills/differential-review/SKILL.md).

### security-baseline

| Checklist item | Result | Evidence |
|---|---|---|
| Network allow-list; internet denied; refusals logged | **FAIL** — backup exception is not propagated through enforcement | `OFF:79`, `OFF:87`; finding B4 |
| Secrets encrypted; never exposed after saving | **PASS** | `OFF:67`, `ACC:127` |
| Local login, strong KDF, lockout; optional users table excluded | **FAIL** — password rules are sound, bootstrap reveal lacks authenticated delivery | `ACC:115`, `ACC:117`, `ACC:118`, `ACC:121`; B5 |
| SQL/retrieval scope before model exposure | **PASS** | `ACC:78`, `ACC:90`, `ACC:93` |
| No passwords/customer text in logs by default | **PASS** | `ACC:150`, `config/config.schema.yaml:261` |
| Source account checked for write rights | **PASS** | `docs/THREAT_MODEL.md:17`, `config/config.schema.yaml:64` |
| Web Reader blocked words | **N/A** — deferred feature; policy retained | `config/config.schema.yaml:93`, `docs/EVALUATION.md:21` |
| Configured chat retention and real deletion | **PASS**, specification only | `config/config.schema.yaml:176`; security skill’s deletion requirement |
| Loopback engine; TLS/per-user sessions before LAN | **PASS** | `OFF:62`, `docs/THREAT_MODEL.md:23` |
| Cache includes scope/version/watermark/ACL epoch; latest revalidated | **PASS** | `ACC:95`, `ACC:96` |
| Retrieved/uploaded text cannot override plans/tools | **PASS** | `SEM:266`, `docs/THREAT_MODEL.md:21`, `docs/THREAT_MODEL.md:34` |
| Model checksum before loading | **PASS** | `OFF:59`, `OFF:142` |
| HMAC/Ed25519 with export | **N/A** — explicit feature deferral | `docs/OWNER_DECISIONS.md:71`, `docs/EVALUATION.md:21` |
| S1–S22 mandatory tests, zero failures | **N/A** — product execution unbuilt; applicable-feature gating explicit | `docs/EVALUATION.md:21` |
| Default-deny across indexing/retrieval/context/cache/log/export; no model credentials; latest fails closed | **PASS** | `ACC:64`, `ACC:78`, `ACC:90`, `ACC:93`; `docs/OWNER_DECISIONS.md:33` |

### knowledge-lifecycle

| Checklist item | Result | Evidence |
|---|---|---|
| New immutable version per build/refresh | **PASS** | `PUB:53`, `PUB:56` |
| Detect watermarks/deletes/schema/document hashes/admin changes | **PASS** | `PUB:92`, `PUB:105`; `docs/ARCHITECTURE.md:37`; `config/config.schema.yaml:130` |
| Re-infer affected schema; demote unproven items | **PASS** | `PUB:62`, `docs/EVALUATION.md:22`, `config/config.schema.yaml:228` |
| Impact analysis includes items/metrics/regressions/saved questions | **PASS**, inherited design obligation | `docs/ARCHITECTURE.md:37`; `knowledge-lifecycle/SKILL.md:10` |
| Conflicts block dependents; preserve admin definitions/authority | **PASS** | `docs/KNOWLEDGE_LAYER_SPEC.md:139`, `:169`; `docs/ARCHITECTURE.md:58` |
| Publish checks; closed-period/golden regression preservation | **PASS** | `PUB:64`; `docs/EVALUATION.md:35`; `docs/KNOWLEDGE_LAYER_SPEC.md:133` |
| One-call rollback restores prior answers | **PASS** as requirement; **N/A** execution | `docs/ARCHITECTURE.md:37`, `docs/EVALUATION.md:23` |
| Expose freshness, trust shares, conflicts, last evaluation | **PASS** | `PUB:93`; `docs/KNOWLEDGE_LAYER_SPEC.md:165`; `docs/ARCHITECTURE.md:43` |
| P3 per-source schedules/retries/max-age; no watermark advance on failure | **PASS** | `PUB:93`, `PUB:95`, `PUB:105`, `PUB:106` |
| OWN-11 wake catch-up, explicit host, truthful stale state | **PASS** | `PUB:93`, `PUB:103`, `PUB:183`, `PUB:186` |
| Live latest; atomic/idempotent publication; deletion/revoke invalidation; rollback cannot restore access | **PASS** | `PUB:66`, `PUB:84`; `ACC:93`, `ACC:96`, `ACC:106` |
| Disaster restore supporting lifecycle continuity | **FAIL** — encrypted clean-host recovery lacks key recovery | `PUB:118`, `PUB:123`; B3 |

### semantic-query-planner

| Checklist item | Result | Evidence |
|---|---|---|
| Aggregate facts separately before drill-across | **PASS** | `SEM:150`, `docs/SEMANTIC_QUERY_PLANNER.md:27` |
| Many-to-one paths; declared allocation bridge for many-to-many | **PASS** | `SEM:65`, `docs/SEMANTIC_QUERY_PLANNER.md:28` |
| Dimension additivity; ratios of sums | **PASS** | `SEM:100`, `SEM:102` |
| No finer grain; no sample/complete totals | **PASS** | `SEM:139`, `SEM:254`, `SEM:260` |
| Evidence-based ambiguity, labels/alternatives; missing path refusal | **PASS** | `docs/SEMANTIC_QUERY_PLANNER.md:34`, `:35`; `SEM:142` |
| Numeric answer plan certificate | **PASS** | `docs/SEMANTIC_QUERY_PLANNER.md:37`, `SEM:130` |
| R13 same filters | **PASS** | `SEM:103` |
| R14 coverage | **PASS** | `SEM:103` |
| R15 one fact version | **PASS** | `SEM:103` |
| R16 historical attribution | **PASS** | `docs/SEMANTIC_QUERY_PLANNER.md:41`, `SEM:55` |
| R17 member-specific parameters | **PASS** | `docs/SEMANTIC_QUERY_PLANNER.md:42`, `SEM:63` |
| R18 partial periods | **PASS** | `SEM:103` |
| R19 weighting/distinct/empty semantics | **PASS** | `SEM:102`, `SEM:103` |
| QP-01–18 catch measured traps on both variants | **PASS** as test specification; **N/A** execution | `docs/SEMANTIC_QUERY_PLANNER.md:74`, `:95`, `:97` |
| Associated deterministic verifier preserves numerical truth | **FAIL** | `SEM:29`, `SEM:212`; B2 |

### local-llm-ops

| Checklist item | Result | Evidence |
|---|---|---|
| 1. User-supplied loopback llama-server; no runtime download/bundled core runtime | **PASS** under current owner/reuse precedence | `docs/OWNER_DECISIONS.md:14`, `OFF:57`, `OFF:61`, `docs/REUSE_MAP.md:23` |
| 2. Loopback, no CORS/tools, zero-egress testing | **PASS** as design; **N/A** runtime proof | `OFF:61`, `OFF:131`, `OFF:139` |
| 3. Pinned GGUF SHA/license; import/every-load checks | **PASS** | `OFF:50`, `OFF:52`, `OFF:59` |
| 4. Versioned external prompts; config temperature/context | **PASS** as planned structure | `config/config.schema.yaml:166`, `:167`, `:170` |
| 5. Constrained output; no model calculation; retry once then refuse | **FAIL** — precise invalid-output retry policy is not carried into the runtime contract | `OFF:131`; `config/config.schema.yaml:236`; B6 |
| 6. Timeouts and bounded queue/backpressure | **FAIL** — concurrency cap exists; pending queue bound/overflow behavior unspecified | `config/config.schema.yaml:169`, `:174`; B6 |
| 7. Model-independent semantics; embedding-only rebuilds; measured bake-off | **PASS** as plan | `PUB:82`; `docs/V6_3_START_HERE.md:95`; local-model skill item 7 |
| OWN-12 real tiny model | **PASS** as binding G0 obligation; selection not yet done | `docs/OWNER_DECISIONS.md:14` |

### desktop-cross-platform

| Checklist item | Result | Evidence |
|---|---|---|
| 1. Current requirements/reuse/security; no required admin install/service changes | **PASS** as selected boundary | `docs/REUSE_MAP.md:11`, `:27`, `:29`; `OFF:54` |
| 2. Exact OS/native components/provenance/licenses/dependency closure | **N/A** — G0 deliverable | `docs/V6_2_GATES_G0_G10.md:7` |
| 3. Clean standard-user launch/connect/failure/relaunch/offline | **N/A** — application absent; later proof | `docs/V6_2_GATES_G0_G10.md:8`, `:17`, `:25` |
| 4. Paths/Arabic/keyboard/logs/data location/backup/removal | **FAIL** for backup recovery design; remaining execution **N/A** | `PUB:118`, `PUB:123`; gates `:15`, `:17`; B3 |
| 5. Exact environment/hash/commands/timings/limits/rollback report | **N/A** — required G0/later evidence | gates `:7`, `:14`, `:17` |

### sqlserver-readonly

| Checklist item | Result | Evidence |
|---|---|---|
| 1. pymssql default; pyodbc only with preinstalled driver | **PASS** — schema alignment explicitly scheduled | `OFF:43`, `OFF:54` |
| 2. HAS_PERMS_BY_NAME/write-right refusal | **PASS** as required procedure; **N/A** live execution | SQL skill item 2; `docs/THREAT_MODEL.md:17` |
| 3. Expanded SQL AST, single statement, DML/DDL/EXEC/INTO rejection, parameters | **PASS** | `SEM:150`, `SEM:152`, `SEM:153`, `SEM:154` |
| 4. NVARCHAR/Arabic values and identifiers | **PASS** as test obligation | SQL skill item 4; `docs/OPEN_ITEMS.md:28` |
| 5. Metadata/partitions/ranges/fill scan | **PASS** as discovery requirement | SQL skill item 5; `docs/ARCHITECTURE.md:26` |
| 6. Connector-owned credentials; incremental cursor; live latest/watermarks; golden SQL | **PASS** | `PUB:66`, `ACC:102`, `ACC:106`; SQL skill item 6 |
| TLS/no-admin feasibility | **N/A** — expressly unresolved technical proof at G0 | `OFF:84`, `OFF:85`, `OFF:144` |

### test-golden

| Checklist item | Result | Evidence |
|---|---|---|
| 1. Independent reference SQL; do not alter goldens to pass | **PASS** | `docs/EVALUATION.md:16`, `:34`; whitespace-ignored baseline diff shows no golden-value changes |
| 2. Explicit per-metric abs_tol/rel_tol | **FAIL** — CSV has prose tolerance; verifier reuses inference tolerance | `poc/golden/golden_questions.csv:1`, `:2`; `SEM:212`; B2 |
| 3. Planted cause first at required claim level; exact evidence | **PASS** | `docs/EVALUATION.md:18`, `SEM:202`, `SEM:249` |
| 4. B1–B4 plus deletion/stale/revoked controls | **PASS** as planned matrix | `docs/EVALUATION.md:20`; `ACC:183`, `ACC:189`; `PUB:167` |
| 5. Variant parity runner | **N/A** — skill explicitly says not implemented yet | test-golden item 5; `docs/EVALUATION.md:5` |
| 6. Wrong-number/epoch/ACL anti-gaming | **PASS** as required strategy; **N/A** product execution | `SEM:267`, `ACC:187`, `ACC:188`; `docs/ARCHITECTURE.md:38` |
| 7. Authorized regeneration and dated UAT records | **PASS** as process; regeneration **N/A** | `docs/KIT_USAGE_POLICY.md:25`, `docs/EVALUATION.md:36` |

### spec-to-code-compliance

| Checklist item | Result | Evidence |
|---|---|---|
| Authoritative spec versus enforcement; distinguish roadmap absence | **PASS** for manual contract-to-plan review | `TRACEABILITY.md:3`, `PROJECT_HQ/09_BACKGROUND.md:10` |
| Per-requirement agents, independent refutation, schema-bound records | **N/A** — prohibited by this brief | installed `SKILL.md`, “Do not check requirements in this context” |
| Implemented/partial/contradicted/absent/undecidable classification | **PASS** for scoped design findings; no implementation completeness claim | B1–B6; `TRACEABILITY.md:3` |
| Reverse-direction undocumented behavior | **PASS**, limited to inspected contracts/tooling | `tools/check_review_record.py:87`, `:366` |
| Report exclusions/unverified requirements | **PASS** | Runtime items above explicitly N/A; full automated workflow not claimed |
| Severity by consequence | **PASS** | Concrete consequences/fixes below |

### differential-review

| Checklist item | Result | Evidence |
|---|---|---|
| Baseline/history and risk triage | **PASS** | `be29099..62d126c`: nine commits; 127 changed files; Git log/diff inspected |
| All changed files analyzed | **FAIL / coverage limit** — surgical review, not exhaustive review of archives/generated/binary files | baseline diff stat; 127 files |
| Blame/history on security-sensitive changes | **PASS** for reported paths | B2 originates `efaba9c`; B5 `361cda9`; B3/B4 `62d126c` |
| Test coverage inspected | **PASS**, static only | `tests/test_review_record_tiers.py:258`, `:301`, `:317`; no tests executed |
| Quantitative high-risk caller blast radius | **N/A** for unbuilt runtime contracts; tooling review incomplete | `PROJECT_HQ/09_BACKGROUND.md:10`; no runtime call graph exists |
| Concrete adversarial scenarios | **PASS** | B2, B4, B5 |
| Specific lines and commits | **PASS** | findings below |
| Report file generated | **N/A** — explicitly prohibited | user’s read-only instruction |
| Summary and honest limitations | **PASS** | this report; no claim of complete differential certification |

## 2. FINDINGS

### B1 — **[blocker] Active governance sources are forbidden by the file map**

`docs/KIT_FILE_MAP.md:343` labels the authoritative G0–G10 gates **HISTORICAL**; `:345` does the same to the active review protocol. Yet `docs/KIT_USAGE_POLICY.md:8` and `docs/V6_3_START_HERE.md:5` require those documents.

The hardened checker now rejects any historical source at `tools/check_review_record.py:97`. A truthful G0 packet citing its required gate document therefore fails structural validation.

**Fix:** classify the active gate/protocol documents—and other still-active inherited governance files—as current build rules, distinguish historical clauses explicitly, update counts, and add a positive preflight test citing the real G0 gate document. Re-stamp afterward.

This is distinct from the previously fixed absence of historical-source checking: the new enforcement exposes incorrect classifications.

### B2 — **[major] Verifier tolerance permits incorrect answers**

`SEM:212` uses `auto_build.rule_tolerance` for answer equality. Its default is **1.0**, editable up to **1000** (`SEM:29`).

Concrete counterexample: `SEM-VER-005` verifies **4 tickets** (`SEM:250`). A draft asserting **5 tickets** differs by 1 and satisfies the specified tolerance. This defeats the deterministic numerical-truth guarantee even when metric/filter/period bindings match.

The golden CSV also supplies prose tolerance rather than the skill’s structured per-metric `abs_tol`/`rel_tol` (`poc/golden/golden_questions.csv:1`).

**Fix:** separate inference-fit tolerances from answer verification. Require exact integer/count equality; render displayed numbers from verified values; define explicit metric/unit tolerances and rounding. Add 4→5, zero→one, percentage-normalization and rounding-boundary negatives. Preserve existing golden values.

History: tolerance introduced in `efaba9c`; the earlier claim-swapping fix remains valid.

### B3 — **[major] Newly encrypted backups lack replacement-host key recovery**

`PUB:118` stores the AEAD key in Windows vault/DPAPI; `PUB:123` requires clean replacement-host restore. No recovery-key export, escrow, wrapping, import or rotation protocol connects those requirements.

If the original PC/profile is lost, possessing the encrypted network backup does not establish that the replacement PC can decrypt it. The existing restore vectors do not prove that prerequisite.

**Fix:** specify authenticated offline recovery-key provisioning, separate custody, key IDs/rotation, and a no-code recovery/import flow. Extend the clean-host drill to start without the original Windows profile and decrypt both backup and ledger before integrity checks and quarantine.

History: new encryption requirement in `62d126c`; this does not reopen the already-fixed quarantine/revocation rules.

### B4 — **[major] Backup-share egress was added without completing its enforcement path**

`OFF:79` permits the backup host, but:

- Config-map safe range still permits only loopback plus SQL hosts (`OFF:23`).
- Python enforcement remains `{127.0.0.1, validated_sql_ip_literals}` (`OFF:87`).
- Resolution/port/TLS design describes SQL, not the share transport (`OFF:81`).
- No acceptance vector proves allowed encrypted backup transfer and rejection of an unapproved share.

A literal implementation either blocks approved backups or introduces an unguarded file-transfer path.

**Fix:** define the backup transport and its host/address validation, credentials, ports, redirect/referral behavior and enforcement boundary. Propagate the exception through maps/messages and add allowed-host, denied-host, unreachable-share and retry tests.

History: exception added in `62d126c`.

### B5 — **[major] Guided bootstrap reveal weakens the earlier token protection**

`ACC:115` says setup requires an OS-user-bound token, but also directs the browser wizard to reveal that token merely on “the local machine.” `ACC:162` includes the token in the setup message; `ACC:192` tests the successful reveal only.

A second local OS user can reach a loopback HTTP endpoint. The contract supplies no authenticated mechanism proving that the requesting browser belongs to the owning SID before revealing the token.

**Fix:** use an owner-only launcher handoff or OS-authenticated local channel to establish a short-lived setup session. Do not disclose the token to an arbitrary unauthenticated loopback client. Add a different-Windows-user denial test while retaining the no-code wizard.

History: the reveal was added in `361cda9`, after the earlier bootstrap race was fixed. This is a regression in token delivery, not repetition of that closed finding.

### B6 — **[minor] Model failure/backpressure rules are not sufficiently specified**

The skill requires one invalid-output retry then refusal, plus bounded queue backpressure. The schema gives `max_concurrent_requests` (`config/config.schema.yaml:169`) and a general answer deadline (`:174`), but no pending-queue capacity/overflow rule. `answer.self_correction_rounds` defaults to 2 (`:236`) without distinguishing malformed model output from SQL correction.

**Fix:** add explicit admin-visible queue capacity, queue deadline/overflow behavior, and separate malformed-output retry policy. Add invalid JSON twice, queue saturation, cancellation and unavailable-model vectors to G1.

## 3. G0 READINESS

The missing product runtime, UI, scheduler and variant runner are **not themselves reasons to block G0**. G0 is the inventory/research gate (`docs/V6_2_GATES_G0_G10.md:25`).

Before issuing the start stamp:

1. Correct B1 and bind the resulting source versions into the G0 packet.
2. Record B2–B6 corrections or explicit blocking dependencies before their implementing work orders.
3. Freeze `WO-G0`: product-code root, dev PC and owner’s low-spec PC, permitted disposable workspace, exact commands, artifacts and hold conditions. These remain explicitly pending at `PROJECT_HQ/03_PHASES_AND_STATUS.md:14`.
4. Populate `12_START_CHECKLIST.md`; currently it is only a README placeholder (`PROJECT_HQ/README.md:17`).
5. Include OWN-12’s real tiny GGUF selection/license/hash and OWN-13’s G1 CI boundary. No fake model; no first push without the recorded owner approval.

**RUN REQUESTS — not executed**

- **After corrections:** independent validator runs the 11 contract checks, unit suite, skill/review-record checks and bundle `--check`, on an authorized disposable synthetic copy. Include a preflight citing the active gate document.
- **During G0:** record both PCs’ exact OS/build/runtime/resources; offline dependency closure, wheel/native-library availability, licenses/SBOM/hashes; select and pin the real tiny model and llama-server binary.
- **During G0 feasibility work:** verify pymssql encrypted certificate-validated connection strategy; Task Scheduler/vault behavior in the four documented states. Distinguish these small feasibility checks from later product integration tests.
- **At implementing gates:** execute B2–B6 negatives, refresh/publish crash tests, real model/queue tests, variant parity and encrypted replacement-host restore. Packet capture requiring elevation belongs to the designated test operator, not the standard-user app.

## 4. VERDICT

**`do_not_start` — withhold the start stamp at `62d126c`.**

The immediate blocker is the contradictory governance source map. Resolve it, freeze the G0 packet, and carry the remaining concrete contract fixes into enforceable dependencies. Existing fixes for password floors, ACL CASE semantics, Windows publication, restore quarantine, OWN-11 and checker hardening should remain closed.