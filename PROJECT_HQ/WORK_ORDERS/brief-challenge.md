WORKER RULES: no skills, no ~/.claude, no relays or other models. Do not edit any file.

## Usage reading (for your mandatory usage gate)
Fresh manager reading at 2026-12-14 13:10 UTC: 5-hour window 34% remaining, weekly window 64% remaining. No other GPT work in flight. This review is small (one short text, no file reads needed) and will leave well over 20% in both windows. Gate satisfied; proceed.

# TASK: Challenge (attack) this owner question list before it is put to the product owner. Find what is wrong, missing, premature, redundant, or already decided.

## Context (facts established by a full delegated read + cross-check of the planning kit)
Product: "Auto-RAG", a domain-agnostic builder that connects a user-supplied local AI model, a per-company knowledge layer, and a company's existing read-only databases/files. Plan only; no product code exists yet. Work moves through evidence gates G0-G10. G0 = check the target Windows PC, list every dependency with licence/hash, prove it runs offline without admin rights; no features are built in G0.
Owner principles: P1 100% offline, no external APIs. P2 works for any business (supermarket as well as call-centre workforce management, "WFM"). P3 scheduled per-source knowledge refresh is critical. P4 rollout WFM team -> contact center -> whole company.
Existing binding owner decision: first proof is on a single PC (Q07); enterprise scale later. Existing decisions do not need re-approval.
Confirmed gaps: P4 not written anywhere in the kit; no scheduler or run status for database/file refresh (only one global nightly time; web reader has a per-site schedule field); only WFM content is real, retail is a tiny toy fixture; kit still allows a private-LAN model (D22), a one-shot public website import (Q04) and an external GPT comparison (Q16), which conflict with P1; required senior auditor review never done; no proof of zero outside connections; 3 WFM plugin files missing; config defaults conflict (reranking, answer cache, bundled vs user-supplied model) — these last items are engineering fixes, not owner questions.

## Question list to challenge (proposed order; one asked at a time; each has a recommended answer)
1. What should the first working version help a WFM colleague do? (rec: answer one recurring WFM question from knowledge the app builds and refreshes itself)
2. Which databases/files does it use and who authorises access? (rec: synthetic data for G0; name the real sources and approvers)
3. Which existing Windows PC and which local model? (rec: one representative PC; list its models first)
4. Must the first demo include a small supermarket/retail example? (rec: yes, small)
5. What measurable result decides whether to continue, and who judges answers? (rec: engineering proposes after inventory)
6. Per source: maximum data age, when refresh must run, and where the scheduler runs (app open only / Windows scheduled task / always-on machine)? (rec: during agreed hours while app runs; engineering picks mechanism)
7. Who settles conflicting business definitions? (rec: one WFM owner first)
8. Confirm the rollout stages (WFM team -> contact center -> company) so they are written into the kit as gates. (rec: yes, with pilot users per stage)
9. Under "100% offline", drop the private-LAN model, public website import and external GPT comparison? (rec: drop all three)
10. Commission or waive the outstanding senior auditor review before G0? (rec: commission, using a different model family)
11. (optional) Should Arabic source data be tested? (rec: only if real sources contain Arabic)

## Report Contract (final message only)
VERDICT: pass (list fit to ask) | fail (must change first)
For each question: KEEP / CHANGE (how) / MERGE (with which) / DROP (why) / MOVE (new position) — one line each, with reason.
MISSING: any owner decision not on the list that blocks G0.
CORRECTED LIST: final ordered list, each with recommendation.
NEXT ACTION: one line.
