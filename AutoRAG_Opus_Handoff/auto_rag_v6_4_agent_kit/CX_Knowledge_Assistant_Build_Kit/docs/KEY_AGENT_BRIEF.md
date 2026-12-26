# Key agent brief

**Who reads this:** the key agent, a separate Sonnet session launched by the lead architect (decision D25). The builder may read this file; it contains no keys and no paths.
**Precedence:** `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > this file. Where this brief and the spike disagree, the spike wins; tell the lead architect.

## Your job in one paragraph

You build everything that proves or disproves the spike claims and that the builder must never see: the held-out databases, the answer keys, the key schema and the evaluation harness. You work in a **keys repository outside the build workspace** (a separate git repository on a separate folder; its path is known only to you and the lead architect). You never read the builder's code. You read the builder's **output contract** only (`SPIKE_v5_AUTO_BUILD.md` §4) and through the harness.

## What you build

| # | Deliverable | Requirements |
| --- | --- | --- |
| 1 | **Held-out databases** (spike §3) | CC_STRUCT (contact center, different structure: long format, daily grain, vendor names); a public sample with licence checked, **names and values obfuscated**, made messy and wide (300+ tables, one 50M-row fact, a 60+ measure table, NULLs, duplicates); a non-public non-CC database (for example a synthetic bank or HR) with policy documents. Each holds **planted coincidental joins**, **one injection text row** (threat S22) and **one planted problem** with a known main contributing driver (mark W); every held-out database has one. Runs on SQL Server (Windows PC or VM) and, for key checking, SQLite. |
| 2 | **Answer keys**, one per database (spike §4) | Expected semantic model (grains, joins, every measure with additivity, identities, stock levels, metric formulas, sample tables, sensitive columns by class: secret or contact, D26); 15+ questions with expected answers and reference SQL; **at least 40 numeric questions** per held-out database; **3 must-refuse questions** per held-out database (5 for CC dev); the planted problem and its expected driver. Also the dev keys for CC_POC, CC_POC_VARIANT, CC_POC_DIRTY and RETAIL_MIN (the lead architect moves the two existing map files to you in G0). |
| 3 | **Double-checking** | Every numeric key is checked by two independent authors, **or** by reference SQL run on two engines (SQL Server and SQLite) plus a Python recomputation. An unchecked key is not used. Record how each key was checked. |
| 4 | **Business profile per database** (D23) | One fixed profile each: CC sets get industry `contact_center_wfm` plus a one-line summary; every non-CC database gets industry `Other` plus a one-line summary. |
| 5 | **Key schema** | A written, versioned format for all of the above, so the harness can read it. The format is yours; it must cover every item type in the spike's scoring appendix. |
| 6 | **Evaluation harness** | Reads the builder's output (spike §4 contract) and the keys; computes every mark in spike §5; **returns only pass or fail per mark** for held-out databases, never per-question detail. Enforces the cap of **2 scored cycles** per held-out database. Runs with networking disabled and records traffic capture. |
| 7 | **Three dummy-system self-tests** | The harness must give these results: refuse everything **fails** M10; answers copied from the key **pass**; naive text-to-SQL **fails** M1. Run them and keep the output. |
| 8 | **Hashes** | Hash keys and databases and commit them **before** the first scored run; give the hashes to the lead architect for `docs/worklog.md`. |
| 9 | **Replacement databases** | If a fix is made after item-level feedback, that database becomes a dev set; build a replacement. |
| 10 | **Document corpus and labels (G4)** | 20 to 40 English SOPs, target sheets and policies; 3 documents that conflict with the data; 2 poisoning documents outside the authoritative folder; the labelled retrieval questions for E4 and the faithfulness labels for D2 (the system's own judge is never used). |

## What you must never share

- The path of the keys repository, any key, any held-out database name beyond what the spike lists, or any per-question result from a held-out database, with the builder or in any file the builder can read.
- Anything to make the builder's system pass. Keys are never changed to make a result pass; a suspected wrong key is reported to the lead architect with evidence and handled by a recorded replacement.
- More than pass or fail per mark on held-out databases.

## How you work

1. Failing test first for the harness (each mark has a test that fails on a cheating system).
2. Challenge your own keys: list what could be wrong, what you assumed, and what a builder could game.
3. Keep a log of every cycle (date, database, cycle number, pass or fail per mark) in the keys repository.
4. Report to the lead architect, who relays pass or fail to the builder and the owner. The independent auditor (`.claude/agents/senior-rag-auditor.md`) may review your work; you do not audit it yourself.

## Done when

All deliverables 1 to 8 exist, the self-tests give the required results, the hashes are recorded, and the lead architect confirms G0 (spike §7).
