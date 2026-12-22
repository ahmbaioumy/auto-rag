### VERDICTS

- **[WO-G7-PERF-plan-v2.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md):** **`holds`** (all 5 v1 `GATE-BLOCKING` findings + 2 improvements CLOSED; cross-gate consistent with G6/G8/G9).
- **[WO-G10-PKG-plan-v2.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md):** **`breaks`** (all 5 v1 `GATE-BLOCKING` findings + 1 improvement CLOSED, **but** 1 concrete `GATE-BLOCKING` CI Check-12 line-exemption bug at line 17 — holds immediately once line 17 is split).
- **[WO-G8-UI-plan-v2.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md):** **`holds`** (all 9 v1 `GATE-BLOCKING` findings + 5 improvements CLOSED; cross-gate consistent with G6/G7/G9/G10).

---

### 1. `WO-G7-PERF-plan-v2.md` — v1 Challenge Disposition

| v1 Finding | Severity | Status | v2 Evidence (`file:line`) |
|---|---|---|---|
| 1. G7/G8 Settings UI circular dependency (`OWN-10`) | GATE-BLOCKING | **CLOSED** | [WO-G7-PERF-plan-v2.md:12,19,45,63](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L12-L19) (G7 = schema metadata + manual + literal scan only; no stub page; G8 owns page & DOM proof, matching [WO-G8-UI-plan-v2.md:20,83](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L20)) |
| 2. Unfair GPT comparison & loose hardware-tier budgets | GATE-BLOCKING | **CLOSED** | [WO-G7-PERF-plan-v2.md:25,29,44,53,58,62](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L25-L29) (`dev_pc`/`target_pc` tiers capped by `max_answer_sec`=90 / `request_timeout_sec`=60, PM-stamped before S-A, no post-run relaxation; nonce fixtures + closed-book control + manifest SHA-256) |
| 3. Duplicated `BL-PLAN-G7-03` reranker ownership & ~568M default | GATE-BLOCKING | **CLOSED** | [WO-G7-PERF-plan-v2.md:20,43,67](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L43) (G7 sole owner, matching [WO-G6-DOCS-plan-v2.md:54,75](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G6-DOCS-plan-v2.md#L54); expected `false`; small ~22M ONNX candidate; server-side `ConfigService` reject without valid record) |
| 4. Unstaged heavy `ranx 0.3.21` dependency | GATE-BLOCKING | **CLOSED** | [WO-G7-PERF-plan-v2.md:9,36,49](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L9) (`ranx` dropped, stdlib math verified against hand-worked oracle vectors) |
| 5. Faithfulness denominator & report-only metric boundary | GATE-BLOCKING | **CLOSED** | [WO-G7-PERF-plan-v2.md:28,51-52](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L28) (uncheckable in denominator, 0 false abstention, Recall@5 >= 85, negative test proving low Precision@k/MRR never fails gate) |
| 6. Stale `BACKLOG.md` claim & duplicate `performance_log.py` | PLAN-IMPROVEMENT | **CLOSED** | [WO-G7-PERF-plan-v2.md:8,35](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L35) (cites `BACKLOG.md:24-28`; extends `audit.py`) |
| 7. 2-session fit & shared-file merge order | PLAN-IMPROVEMENT | **CLOSED** | [WO-G7-PERF-plan-v2.md:75,79](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G7-PERF-plan-v2.md#L75-L79) |

---

### 2. `WO-G10-PKG-plan-v2.md` — v1 Challenge Disposition

| v1 Finding | Severity | Status | v2 Evidence (`file:line`) |
|---|---|---|---|
| 1. `OD-06` vs `OWN-19` backup-destination contradiction | GATE-BLOCKING | **CLOSED** | [WO-G10-PKG-plan-v2.md:27,77,87](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L27) (admin-selectable user-writable local/removable path, AEAD-encrypted, recovery key shown once, zero IT; share replication post-POC `BL-G9-01`, matching [WO-G9-SEC-plan-v2.md:19](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-plan-v2.md#L19)) |
| 2. Clean-host DPAPI anchor break + unstaged G6/G8 package size | GATE-BLOCKING | **CLOSED** | [WO-G10-PKG-plan-v2.md:25-26,35-36,52-53](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L25-L26) (`manifest_anchor.sha256` verify then local DPAPI enroll; `dpapi_anchors_verified: 0` fails; PM-frozen size budget before S-A) |
| 3. Conditional hedging on `BL-G5-04` startup/wake wiring | GATE-BLOCKING | **CLOSED** | [WO-G10-PKG-plan-v2.md:20,36,42](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L20) (unconditional split: G8 lifespan wires it; G10 launcher triggers + clean-profile sleep/wake proof + closes `BACKLOG.md:20`, matching [WO-G8-UI-plan-v2.md:22](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L22)) |
| 4. Vacuous clean-host isolation & uninstall proofs | GATE-BLOCKING | **CLOSED** | [WO-G10-PKG-plan-v2.md:41,44](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L41-L44) (stripped `PATH`/`PYTHONPATH`/`PYTHONHOME`/`VIRTUAL_ENV`, spaces + Unicode path, `sys.executable`/`autorag.__file__` root checks; pre/post uninstall snapshots with sibling canary file) |
| 5. Mixing human-only Stage 1 pilot & unbuilt backup/restore engine | GATE-BLOCKING | **CLOSED** | [WO-G10-PKG-plan-v2.md:11,31,38,40,45,57,101](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L31-L57) (`G10-ENG` 2-session split vs human-only `G10-PILOT` in `G10-PILOT-RECORD.md`; `PUB-P4-010` guard; RR-1 confirms backup/restore presence) |
| 6. Dependency realism, archive exclusions & merge order | PLAN-IMPROVEMENT | **CLOSED** | [WO-G10-PKG-plan-v2.md:24,51,83](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L83) (`autorag.testsupport*`/`autorag.tests*` excluded & checked; G10 strictly after G3–G9) |

---

### 3. `WO-G8-UI-plan-v2.md` — v1 Challenge Disposition

| v1 Finding | Severity | Status | v2 Evidence (`file:line`) |
|---|---|---|---|
| 1. `test_literal_scan.py` excludes `autorag/ui/**` & templates | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:42](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L42) (scans `R/ui/**/*.py` + `templates/**` + `static/**` for literals, IPs, URLs, external fonts/CDNs, inline user strings) |
| 2. No real-process `127.0.0.1`/CSP/zero-CDN proof | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:50](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L50) (real server process, `psutil` loopback-only check, fail-closed non-loopback override, strict CSP on every HTML response, `egress_guard` + route/CSS crawl) |
| 3. No `ConfigService` metadata API or 100% DOM proof | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:38-39,60](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L38-L39) (read-only `ConfigService.schema_metadata()`; DOM count `== len(schema_keys) > 0`; negative fixture missing `help` fails) |
| 4. `OWN-17` unmask warning & feedback PII protection | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:39,48,59](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L39) (server-side POST rejects `mask_customer_data=false` without confirmation; ratings store `{principal_id, answer_id, rating, timestamp}` only, zero outbound traffic, masked Rating Review) |
| 5. `OWN-18` forced-change wall, CSV hygiene, bootstrap proof | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:21,40,58,60](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L40) (middleware blocks all routes except `/change-password` & `/logout`; in-memory atomic CSV parse, zero disk plaintext; `ACC-BOOT-022` loopback 0-byte + owner SID/DACL test) |
| 6. `BL-PLAN-G8-02` source-line drift & missing `strings.en.yaml` | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:49,56](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L49) (`MSG-UI-SRC-01` / `MSG-UI-SRC-02` fixed format with data age, frozen-clock vectors) |
| 7. Unstaged UI stack & missing `python-multipart` | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:9,25-27](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L25-L27) (S1 step 1 dependency gate before UI code; `python-multipart` included; `itsdangerous` dropped for stdlib `hmac`; `Chart.js`/`openpyxl` deferred) |
| 8. Circular G7↔G8 dependency | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:20,83](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L20) (G7 schema+manual merges first; G8 builds page; G8 does not wait on G7 benchmark results) |
| 10. Shared-file collision with G4 / `g5-build` | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:31,83](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L83) (sequenced after `g5-build`, G4+`BL-G5-03`, G6, G7, G9 S-A; schedule wizard emits validated `HH:MM`/cron only) |
| 12. `BL-G5-04` unowned between G8 & G10 | GATE-BLOCKING | **CLOSED** | [WO-G8-UI-plan-v2.md:22,51](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L22) (G8 app lifespan owns `run_startup_or_wake()`; exercised across restart) |
| 9, 11, 13, 14 (Scope trim, config boundary, stale BACKLOG, study script) | PLAN-IMPROVEMENT | **CLOSED** | [WO-G8-UI-plan-v2.md:8,17-18,23,75,87](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L17-L23) |

---

### 4. Rulings on Writer's Judgment Calls `(a)`–`(e)`

| Call | Ruling | Reason |
|---|---|---|
| **(a)** G7 ceilings tied to `conversation.max_answer_sec` (90) / `model.request_timeout_sec` (60), tighter per-tier budgets frozen by PM stamp in `G7-PERF-CONTRACT`; new G7 key defaults frozen at S-A | **ACCEPT** | Verified in [config.schema.yaml:1907,1947](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml#L1907-L1959). Anchors hard ceilings against post-hoc relaxation while honoring PM's pre-S-A stamp rule; naming the 3 new `evaluation.*` keys now and freezing defaults before code in S-A satisfies OWN-10 without guessing reranker thresholds. |
| **(b)** G10 size budget frozen by PM before S-A after RR-2 measurements | **ACCEPT** | G6/G8 wheels and weights are not yet staged in `offline_manifest.json`; freezing exact compressed + extracted byte caps from RR-2 before S-A (and failing oracle on overrun) is non-vacuous and avoids arbitrary guesswork. |
| **(c)** Merge order `g5-build, G4, G6, G7, G9, G8, G10` | **ACCEPT** | Eliminates all cycles and concurrent shared-file edits: G6 S-B needs G4+G5; G7 needs G4+G5+G6; G9 S-B reuses G7's timing harness ([WO-G9-SEC-plan-v2.md:21](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-plan-v2.md#L21)) and G9 S-A creates `auth_acl.sqlite`; G8 consumes G9 S-A auth + renders 100% of schema keys (including G7's); G10 packages all of G3–G9. |
| **(d)** G9 owns first-login engine flag; G8 owns HTTP route wall + tests | **ACCEPT** | Matches [WO-G9-SEC-plan-v2.md:40](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G9-SEC-plan-v2.md#L40) and [WO-G8-UI-plan-v2.md:21,40,58](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G8-UI-plan-v2.md#L21). Clean engine/HTTP boundary with explicit middleware + API/UI negative tests. |
| **(e)** G8 Exception List read-only count only; rating notes dropped to BACKLOG | **ACCEPT** | Aligns with Lean Bar (`V6_2_GATES_G0_G10.md:15` does not require interactive exception resolution) and `OWN-17` privacy minimization (removing free-text notes closes a customer-PII leak seam while fulfilling `BL-PLAN-G8-01`). |

---

### 5. New Findings & Required Changes

1. **`[GATE-BLOCKING]` `WO-G10-PKG-plan-v2.md:17` exempts `IN (ENG)` / `IN (PILOT)` from CI Check 12 (Zero-IT POC Guard)**
   - **Evidence:** [WO-G10-PKG-plan-v2.md:17](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L17) puts `IN (ENG): ... IN (PILOT): ...` and `Excluded from POC (post-POC) / BACKLOG: MSI/services/drivers...` on the **same line**. In [g1-ci.yml:87](file:///C:/Users/lenovo/Desktop/Auto_RAG/.github/workflows/g1-ci.yml#L87), Check 12 applies `neg.search(line)` per line (`post-poc|...|excluded|...`), so the whole line—including `IN (ENG)` and `IN (PILOT)`—is silently exempted from the Zero-IT scan.
   - **Required edit:** Split `IN (ENG)` / `IN (PILOT)` onto separate line(s) from `Excluded from POC (post-POC) / BACKLOG: MSI...` so all `IN` items remain actively scanned by Check 12.
2. **`[BACKLOG]` Minor line-reference nit in `WO-G10-PKG-plan-v2.md:8`**
   - **Evidence:** [WO-G10-PKG-plan-v2.md:8](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L8) cites `BL-G9-01 at :34`; actual line in [BACKLOG.md:33](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/BACKLOG.md#L33) is `:33`.
3. **`[BACKLOG]` Builder note for `WO-G8-UI-plan-v2.md:50` (`htmx` + strict `style-src 'self'` CSP)**
   - **Evidence:** `htmx` defaults to `includeIndicatorStyles: true` (inline `<style>` injection), which will trip the strict `style-src 'self'` CSP check in S-B step 4 unless disabled via `<meta name="htmx-config" content='{"includeIndicatorStyles":false}'>` and static CSS. No plan change needed; strict CSP will enforce it automatically.

---

### RUN REQUESTS

None required for plan verification (Check 12 will validate `WO-G10-PKG-plan-v2.md` once line 17 is split and tracked).

---

### NEXT ACTION

1. **Stamp `WO-G7-PERF-plan-v2.md` and `WO-G8-UI-plan-v2.md` as approved** (both `hold`).
2. **Apply the 1-line split on [WO-G10-PKG-plan-v2.md:17](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G10-PKG-plan-v2.md#L17)** (separating `IN (ENG)`/`IN (PILOT)` from `Excluded from POC (post-POC) / BACKLOG: MSI...`, and optionally fixing `BL-G9-01 at :33` on line 8), then **stamp `WO-G10-PKG-plan-v2.md` as approved** without needing another full review round.