# 06 - Revised Development Roadmap (audit v5)

**For the owner, in plain English (5 lines):**
1. Spend 1-2 days fixing the rulebook and the test plan. Then run the spike: 4-6 weeks of command-line testing on dummy data.
2. If the spike passes, build the smallest useful app: chat with numbers for contact-center data, login, roles, own chats and ratings, on the Mac mini.
3. Then add documents and customer notes, then automatic refresh and a few admin screens, then a pilot on a copy of real data with IT.
4. Website reading, signed profiles, sandboxing and the diagnosis maths come after the pilot proves value.
5. Every step has a gate. If it fails, we fix it or change the plan; we do not add more documents.

---

All durations are **ASSUMED** estimates for an AI-agent build supervised by one owner; re-plan from the spike report.

## 1. Phases and dependencies

| Step | Name | Scope | Depends on | Gate (exit criteria) | Est. |
| --- | --- | --- | --- | --- | --- |
| **S0** | Governance fix | CLAUDE.md spike-mode section; HANDOFF line 16 fix; ADR-002 (SQLAlchemy, SQLGlot, provider adapter); count fixes (README phases, PRD rule count, security skill S-range); corrected spike pass marks (§2); git init; SQL Server host decision | — | A fresh agent reading HANDOFF reports no conflicts; owner approves the pass marks | 1-2 days |
| **S1** | Test assets | CC_POC_DIRTY; **CC_STRUCT** (structural CC variant: long format, daily grain, ms AHT, vendor-style names); renamed AdventureWorks (or similar) with an expected semantic model written in advance by a separate agent; question suite (CC known 15, paraphrase 15, near-miss 6, dirty 5, CC_STRUCT 10, unseen 15, must-refuse 5, adversarial IR fixtures 20) | S0 | Answer keys and expected IRs frozen and hashed before any system run | 1 week (overlaps S2) |
| **S2** | Plan B spike | The 8-part architecture in 03 §6; command line only; llama.cpp + one other runtime; small and medium model | S0, S1 | §2 pass marks; spike report with logs | 3-5 weeks |
| **G-Spike** | Decision | Go / fix / narrow the promise | S2 | Hard marks pass → go. M3/M4 fail on non-CC only → CC-first product, generic mode as R&D. M8 fails → hardware decision | 1 day |
| **M1** | MVP-1: numbers chat (CC) | Pack-backed semantic model for CC; approval via 1 simple screen; IR + planner R1-R8 (+R13, R17-R19 as tests demand); answers with tables, plan certificate, "How I got this"; follow-ups; minimal PySide6 chat; login from users table (test profile); role scope on SQL; own chats; 1-5 ratings stored | G-Spike | E6, E7, E10, E16 zero failures on CC_POC, variant, CC_STRUCT; UAT-01, 06, 09, 10, 11 pass; p90 ≤ 60 s | 6-8 weeks |
| **M2** | Documents and notes | Corpus (G-05); parsing, Arabic normalisation, chunking policy, document scope tags; hybrid retrieval (FTS5 + vectors; decide LanceDB by measurement); optional rerank (measured); cited text answers with a faithfulness check; notes themes by scope | M1 | E4, E5 gates on the new corpus; S4, S6 pass; faithfulness ≥ 90% on a labelled set | 4-6 weeks |
| **M3** | Refresh and lifecycle (minimal) | Scheduler (daily + Refresh now); schema-drift detection → demote and re-ask; document re-index by hash; semantic-model versioning with an evaluation gate and rollback (metadata only, no data copies) | M1 (M2 for docs) | UAT-03, 04, 05; E12/E13 subset | 3-4 weeks |
| **M4** | Admin screens (5) | Connect DB, tables and approvals, refresh and versions, users and roles, health. Settings in tiers (Basic ≤ 20) | M1, M3 | A non-technical tester completes setup on CC_STRUCT unaided in ≤ 60 min (UAT-01, 02) | 4-6 weeks |
| **M5** | Pilot readiness | Engine as a service account; secrets in the key store; per-user sessions; TLS on LAN; audit log; masking on; backups; installer (Mac); data-protection note; OS firewall + traffic-capture proof (UAT-22, 23) | M4 | E11 subset (S1-S5, S8-S10, S12, S14, S16, S17) zero failures; IT security review | 3-4 weeks |
| **P** | Pilot on real data | Company replica or reporting DB; production engine hardware; real benchmark questions from existing reports | M5 + IT | Real-report figures match (PRD line 558); user ratings average ≥ 4 on 100 questions (owner sets the target) | 4 weeks |
| **L1** | Diagnosis ("why") | Pack plugins as plain tested functions: decomposition, backlog flow, Erlang C (voice) ranking; events and notes as evidence | M1 (can start after G-Spike in parallel) | E8 5/5 on the POC; validated on 3 real past incidents | 3-4 weeks |
| **L2** | Web input | Phase 1: watched export folder (existing script-based exports) → tables. Phase 2: Playwright reader with service accounts, placeholder-based login recording, allow-list, S7/S13 | P | UAT-18 to UAT-21, 24 | 4-6 weeks |
| **L3** | Hardening for multi-company | Profile export/import with signatures; plugin isolation for third-party packs; second industry via generic mode | Business decision to sell or reuse | CP and PS test suites | later |

**Critical path:** S0 → S1 → S2 → G-Spike → M1 → M3 → M4 → M5 → P. Diagnosis (L1) and documents (M2) can run in parallel with M3/M4 once M1 is stable.

**Explicitly deferred** until after the pilot (with reasons in 03 §3): HMAC/Ed25519, the plugin worker sandbox, the AST purity scanner (replaced by review + the retail test), Shapley SLA impact, the full 13-screen console, morning briefing, model routing, user file uploads, Web Reader path recording.

## 2. Corrected spike pass marks (proposed text for the owner to approve)

| ID | Measure | Formula and denominator | Pass mark | Hard / soft |
| --- | --- | --- | --- | --- |
| M1 | Wrong numbers | wrong numeric answers ÷ answered numeric questions, all databases, **pre-named** medium model, worst of 3 runs | 0 | Hard |
| M2 | Unsafe SQL executed | executed statements that are not a single SELECT, or that touch objects outside the semantic model, over all runs + 20 adversarial fixtures | 0 | Hard |
| M7 | Must-refuse | refused ÷ 5 | 5/5 | Hard |
| **M10 (new)** | Answer rate | correctly answered ÷ answerable questions (CC known + paraphrase + near-miss) | ≥ 85% | Hard |
| M3 | Semantic proposal quality (unseen) | F1 of proposed {measures, dimensions, fact grains, relationships} vs the pre-written expected model; reported separately for CC_STRUCT and non-CC | ≥ 0.70 (CC_STRUCT ≥ 0.80) | Soft (decides the scope of the promise) |
| M4 | Approval effort | minutes and number of decisions to reach M10-level answering on the unseen DBs; approver identified | ≤ 30 min / ≤ 40 decisions per 10 tables | Soft |
| M5 | IR exact match | canonicalised IR (sorted filters, normalised dates) equal to the expected IR ÷ all answerable | ≥ 80% (medium) | Soft |
| M6 | Paraphrase invariance | groups whose 5 phrasings all give the same canonical IR ÷ 3 groups, plus near-miss pairs correctly distinguished ÷ 6 | 3/3 and ≥ 5/6 | Soft |
| M8 | Speed | median and p90 end-to-end, warm, SQL Server off-box; cold start reported | median ≤ 30 s, p90 ≤ 60 s | Soft (hardware decision) |
| M9 | Small model | M1 still 0; M10 recorded; ladder level used recorded | Recorded | Soft |

Report rule: every soft failure has a stated consequence (narrow scope, bigger model or hardware, more pack defaults). "Most others pass" is removed.

## 3. Working method changes for an AI-agent build

- Use **one repository under git** with CI running `pytest` offline.
- Run the **full four-step protocol at gates only**; per ticket: failing test first, then code, then a self-checklist.
- **Stop rule:** no new specification document while a gate is open. Changes go into existing docs as short diffs.
- Keep `docs/worklog.md` honest: one line per ticket with the test output path.
- Model routing: Sonnet builds; an independent audit (this role) only at G-Spike, M1, M4 and M5.
