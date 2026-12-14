# 01 - Executive Architecture Assessment (audit v6, on kit v5.1)

Reviewer: Senior AI Systems Architect & RAG Auditor, fresh and independent. Subject: git `a5488c3` (v5.1), 11 Dec 2026. No project file was modified (`git status --short` empty after all runs). Labels: **PROVEN** = I ran it or read the line; **ASSUMED** = reasoning or external fact not tested here; **PLANNED** = written in a spec, nothing built.

**For the owner, in plain English (5 lines):**
1. The idea is right and the test data, expected answers and safety rules for numbers are excellent. I re-ran them and they hold.
2. But after many review rounds there is still no program: only documents and scripts. Everything about "automatic" and "any industry" is a promise until the spike runs.
3. Two things in the design could let a wrong number appear without a warning label, and the spike could be passed by accident or by tuning. Both are cheap to fix now and expensive later.
4. "Zero human input" is true only for the build engine. Setup still needs about eight human inputs (read-only DB account, roles, login table, network list, model file and more). Say so plainly.
5. Verdict: APPROVED WITH CONDITIONS. Fix the 2 blockers (P0) and the 14 high items (P1) in the documents first (about 1-2 weeks), then start the spike in stages, not as one 10-week block.

---

## 1. What is GOOD and must be kept

| Keep | Why it is good | Evidence |
| --- | --- | --- |
| Numbers come from data, never from the model; typed query -> deterministic planner -> SQLGlot -> read-only | Correct answer to the "confident wrong number" risk. Refusal is safe for a staffing manager. | CLAUDE.md rule 4, ARCH §4 [PLANNED] |
| Planner traps are real and reproduce | Fan-out 1,192 vs 17,880 offered; SL ratio-of-sums 64.4 vs 76.1; backlog last-value 2,884 vs summed 13,702 (19-26 Nov); REQ_FTE 420 vs 8.75 | My SQLite queries on `cc_poc_reference.sqlite` [PROVEN] |
| Deterministic generators | 4 generators run twice in two temp copies: every output SHA-256 identical to run 1 and to the committed file | Commands in 07 §5 [PROVEN] |
| Golden answers match the reference SQL | 26 reference queries run on both SQLite DBs; 23 match exactly, 3 differ only because the CSV shows the first 5 rows of a longer ordered list (G09, G19, G22); variant DB gives identical numbers | `/tmp/runref.py` output [PROVEN] |
| WFM maths | Erlang C vectors (21 / 60 / 8 agents; SL 82.63 / 92.27 / 89.52) reproduced from my own implementation; driver decomposition P1-P3 reproduced within 0.001 | [PROVEN] |
| Default-do-not-sum, sample/coverage check, label rendered by code, "model alone never raises trust" | Directly addresses the probe's failures (level measures, sample table) | ARCH §3.4, §7; CLAUDE.md rules 5-6 [PLANNED] |
| Held-out databases + keys written by a separate agent, hashed before runs; calibration on dev, scored on held-out | The right shape of evidence for "any industry" | SPIKE §3-4 [PLANNED] |
| Hard marks M1 (0 wrong numbers, labelled or not), M2, M7, M12, A1-add, S | Strong, simple, safety-first | SPIKE §5 [PLANNED] |
| Fixed plan templates, no free agent loop | Testable, cheap in tokens, no loop risk | ARCHITECTURE.md "Question execution" [PLANNED] |
| Authoritative-folder rule for definitions (S20), scoped value index, locked sensitive-column exclusion | Closes poisoning and leakage paths early | THREAT S19, S20; schema `documents.authoritative_folder` [PLANNED] |
| Config discipline | 154 keys: schema == default (0 missing/extra/mismatch), both profiles valid, no locked key overridden | `/tmp/cfgcheck.py` [PROVEN] |
| Honest feasibility probe | It reports its own misses (level measures, samples, IVR feed) | `poc/feasibility/README.md` [PROVEN: re-run identical] |
| Prior audit fixes V1-V10 / 09 residue | PRD trust table now split proof/calibrated; "self-test" renamed in docs; fallback wording = CTE views | grep checks [PROVEN] |

## 2. Overall assessment

**Architecture maturity: design 7/10, evidence 1/10, build readiness 4/10.**

| Dimension | Status | Comment |
| --- | --- | --- |
| Product intent and owner goal | Clear | Fully consistent across README, CLAUDE.md, HANDOFF, PRD, ARCH v5 |
| Safety design for numbers | Strong on paper | Gaps in the "proof" tier definition (P0-2) |
| Automation claim | Overstated | Build pipeline is zero-step; setup is not (P1-12) |
| Evidence | None for the product | Only a 160-line probe, one synthetic DB. `find` shows 6 `.py` files, all under `poc/`; no `engine/`, `desktop/`, `tests/`, `pyproject`, CI [PROVEN] |
| Test design | Good intent, gameable and under-powered | P0-1, P1-4, P1-5 |
| Local-LLM feasibility | Unmeasured, latency risk high | P1-8 |
| Production path | Mostly undefined | Windows/CPU inference, backup of secrets, multi-user capacity (P1-8, 06) |
| Spec hygiene | Improved, still drifting | PRD says 117 settings and 16 categories (actual 154 and 20); ARCHITECTURE C4/C5 contradict v5.1 (P2) |

## 3. Critical weaknesses (details in 05)

1. **P0-1 The "any industry" test can be invalidated by its own protocol**: no limit on held-out re-runs or on what failure detail the builder sees; dev keys sit in the builder's own repo; keys are written by an LLM with no independent validation; the harness is never tested against a cheating system.
2. **P0-2 "Verified (proof)" is not proof of meaning.** A join that passes inclusion and fan-out is only structurally consistent. Numbers built on it would carry no label. The spike has 3 held-out DBs and no planted coincidental joins, so it would not notice.
3. Statistics: A2(b) needs at least 35 flawless accepted items per type (53 if one is wrong) [PROVEN, Wilson arithmetic]. Three held-out databases will not supply that, so the calibrated tier will probably never be earned, and then M11 (<=25% labelled) becomes unreachable.
4. No mark measures "why" answers, yet the POC success criterion 1 is "answers correctly, with the cause".
5. Login depends on a users table with salt and hash in the customer's database (PRD:149-153). Most companies do not have one; this breaks plug-and-play and exposes hashes to the engine.
6. The 10-week spike is really the product core (provider adapter, two connectors, builder, retrieval, planner R1-R19, SQLGlot, labels, cache, harness). For a non-technical owner supervising AI agents, 16-20 weeks is the realistic range [ASSUMED].

## 4. Major risks

Wrong unlabelled number from an accidental join (P0-2); spike passed by tuning (P0-1); local-model latency 3-6 model calls per answer on a Mac mini (P1-8); build load on a production SQL Server (P1-7); real data is messier than 7 clean or synthetic databases (P1-9); user ratings becoming training examples without a gate (P1-10); injection through database text (P1-11).

## 5. Recommended direction

Keep the product and the goal. Change **how it is proven**: (1) fix the two P0 items in the documents; (2) build the evaluation harness first and test it with three dummy systems; (3) run a **deterministic-only structure kill test** on all 7 databases within about 3 weeks before spending LLM time; (4) then answering, then documents; (5) a shadow build on the owner's real schema before any production claim. See 06 for the sequence and 07 for the verdict and the decisions the owner must make.
