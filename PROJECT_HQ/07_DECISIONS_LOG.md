# Decisions Log

Sources: [OWNER_DECISIONS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md), [REUSE_MAP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md), and session rulings (2026-12-14).

## Owner Principles (2026-12-14 — Binding)

- **P1:** 100% offline at runtime (no external APIs; human-staged downloads outside runtime remain allowed). Supersedes private-LAN model (D22), one-shot site import (Q04), and external GPT comparison (Q16/OWN-05) runtime allowances.
- **P2:** Domain-agnostic builder; `contact_center_wfm` is only the first use case / test pack (no core special-casing).
- **P3:** Scheduled per-source refresh is critical (`refresh.mode: scheduled`, per-source schedule, max age, retries, `fail_closed` stale behavior; proven at G5).
- **P4:** Staged rollout: (1) WFM team pilot → (2) contact center → (3) whole company, each as a separate G10 gate with named users and owner-defined exit criteria.
- **OWN-09:** Approved lighter **Tier-S** review path (5 AI steps) for small/use-case tasks not touching data, ACL/security, dependencies, offline, permissions, packaging, UI, or gate exits. Big/risky work keeps full Q28 (**Tier-F**). `tools/check_review_record.py` validates Tier-S records (`tier: S`) since 2026-12-14 (`29cc413`, hardened in `setup-final-fix`).
- **OWN-10 (2026-12-14, Owner-Approved, Binding):** App configured and run by a non-technical admin; zero hard-coded values (every parameter, threshold, schedule, path, and label editable on an in-app settings page with current value, default, recommended value, plain-language hover help, and validated safe range; locked safety floors shown read-only with explanation); built-in manual with index and glossary covering every feature and setting; simple UI.
- **OWN-11 (2026-12-14, Owner-Approved, Binding; resolves `OD-03`):** Refresh host mode is an admin setting (`refresh.host_mode`). Default `catch_up_on_wake`; option `always_on_host` on the settings page with hover help.
- **OWN-12 (2026-12-14, Owner-Approved, Binding):** No fake/stub model. A very small real model (~0.5B quantised GGUF, ~400 MB) runs locally on the dev PC via `llama-server` on `127.0.0.1` (slow answers acceptable). Core engine unit tests need no model. Answer quality is judged on synthetic data (optionally a cloud model with synthetic kit data only), and the final offline proof is on the high-spec PC. G0 measures the dev PC and picks the model, with licence and SHA-256 per `D-REUSE-02`.
- **OWN-13 (2026-12-14, Owner-Approved, Binding):** Test infrastructure: GitHub Actions on a private repo (Windows runner) as a clean-PC check from G1 (needs owner's OK before the first push); Google Colab only for answer-quality checks with synthetic data; real target PCs remain the final proof.

## Owner Q1–Q5 Answers (2026-12-14)

- **Q1 (Hardware):** Run G0 on dev PC first, then owner's low-spec PC; request high-spec PC later (Mac mini 64 GB in older docs is non-binding).
- **Q2 (Offline staging):** Download/stage models and weights once outside runtime; run 100% offline at runtime.
- **Q3 (Question pattern):** Generic question pattern tested with WFM + retail pairs (supports P2 domain-agnosticism).
- **Q4 (Test data):** Use kit test data (`poc/` synthetic fixtures) first.
- **Q5 (Go/no-go authority):** Owner is final judge of correctness and pilot acceptance; engineering proposes go/no-go bars.

## Binding PM Reuse Decisions (`D-REUSE-01..06`, 2026-12-14)

- **D-REUSE-01 (SQL driver):** `pymssql 2.4.8` default read-only SQL Server driver (no admin); `pyodbc` only if IT pre-installed MS ODBC 17/18.
- **D-REUSE-02 (Offline weights & zero egress):** Stage all weights/models (`fastembed` + `bge-m3`, `docling`/`rapidocr`, GGUF) once with SHA-256 + licence; runtime enforces `HF_HUB_OFFLINE=1` and zero-egress test.
- **D-REUSE-03 (Search & vector store):** Ship SQLite FTS5 first; G0 inventories `lancedb 0.42.1` Windows wheel/licence only; pre-filter ACL, delete/tombstone, and crash checks gate G6 entry.
- **D-REUSE-04 (Local LLM runtime):** `llama.cpp` `llama-server` on `127.0.0.1` (user-started LM Studio allowed as OpenAI-compatible loopback alternative) with JSON-schema/GBNF constrained decoding.
- **D-REUSE-05 (Packaging, UI & refresh host):** `python-build-standalone` + FastAPI/Jinja2/local `htmx` loopback UI (`127.0.0.1`). Refresh uses per-user Windows Task Scheduler + in-app `APScheduler`; always-on host deferred to P4 company stage.
- **D-REUSE-06 (OS connection-table monitor, 2026-12-14):** `psutil 7.0.0` (BSD-3-Clause, wheel staged per `D-REUSE-02`) scanning engine PID and managed child PIDs (detect-and-kill watchdog).

## Process & Team Overrides (2026-12-14)

- **B2 before G0:** Owner decision overriding gate-by-gate order so `WO-B2a` (3 WFM plugins) ran before G0 (`WO-B2a-scope.md:5`).
- **Model ladder rule:** Workers follow `Gemini Hydrogen → DeepSeek free → GLM/DeepSeek-pro → GPT Luna → claude-alt/main Sonnet` (Sonnet main account is last resort; if used, Claude Sonnet/Opus cannot audit/challenge that task).
- **Reviewer rule (owner, 2026-12-14):** Reviewers, auditors and challengers only read and judge (read-only viewing commands allowed); all running (tests, scripts, probes) goes to GPT Luna or agy Hydrogen through RUN REQUESTS.
- **Setup batch order (owner, 2026-12-14):** all pending setup items in one round with no review; a full re-audit of the project base comes later. K2 final checks (round-3 re-audit, challenger, client_proxy, area_manager) are deferred to that re-audit.
- **Owner decisions `OD-01..OD-07` (All Resolved 2026-12-14 — zero open owner decisions remain):**
  - `OD-01`: DB note/comment fields searchable as per-source admin setting (`sources.index_db_free_text`), default OFF; privacy warning + ACL scope + retention/deletion rules required; ON for synthetic dev tests.
  - `OD-02`: pilot users and exit criteria decided at G10; PM proposes measurable criteria (answer accuracy, correct refusals, admin tasks done without help) for owner sign-off.
  - `OD-03`: resolved by `OWN-11` (`refresh.host_mode`, default `catch_up_on_wake`).
  - `OD-04`: `pymssql` SQL user/password, no IT install.
  - `OD-05`: snapshot-bounded access up to `max_age_hours`, then blocked; `"latest"` always refused.
  - `OD-06`: backups and `revocation_ledger.jsonl` go to a company network folder with app-level AEAD encryption (key in Windows vault/DPAPI); share host on LAN egress allow-list; queue + warn if unreachable, NEVER fall back to an unencrypted local copy.
  - `OD-07`: OS firewall rules optional, decided at company rollout (Stage 2+); app's own egress guard always on.
- **Token flow (`11_TOKEN_FLOW.md`):** BINDING, approved by the owner 2026-12-14.
- **K2 closure (owner order 2026-12-14):** `client_proxy` and `area_manager` steps are covered by the final challenge (`WORK_ORDERS\final-challenge.md`) plus the `challenge-fix` commit; `WO-K2` is CLOSED when that commit lands.
