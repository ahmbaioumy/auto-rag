# Token-Flow Rules — BINDING (owner approved 2026-12-14)

Goal: maximum value per run across GPT, agy and Claude, with zero waste. Binding since the owner approved it on 2026-12-14. Never skip skills, reuse/search or governance rules to save tokens.

## Evidence (2026-12-14, from `WORK_ORDERS\`)
- K2 scope needed 4 versions and many votes (v1 `6eabc851…` -> v4 `9b04a853…`; `K2-panel-v4-votes.md`): each reviewer round found new points the previous scope could have carried.
- 3 GPT runs produced no verdict: `run-K2v4-B/attempt-1` (brief banned all commands, so Sol could not read files), `run-K2-reauditX` and `run-K2-reaudit3/attempt-2` (brief had no usage-gate reading, so Sol stopped).
- Main-account Sonnet audits cost about 400k tokens each (owner figure; not measured in the archive).
- Full re-audits repeated: round 1 (Sol + Sonnet), re-audit (Sonnet + Neon), planned round 3.

## Rules
1. **Strong models only read and judge.** Reviewers, auditors and challengers (Sol, Astra, Neon, Sonnet, Opus) read files and decide. Tests, scripts and probes go to Hydrogen or Luna.
2. **Validator and running go to Hydrogen or Luna** (a fresh session, not the worker's), via RUN REQUESTS from the reviewer.
3. **Every brief carries the usage reading** (GPT 5h and weekly remaining, agy status) as its first line, and states that read-only viewing commands are allowed. A missing reading or a blanket "no commands" ban wastes the run.
4. **Quota check before dispatch:** run `node scripts/launcher/quota.mjs`; GPT needs 40% remaining in both windows; skip blocked pools instead of launching and failing.
5. **Write the scope once.** Use the gap list (`PRODUCT_GAPS_2026-12-14.md`) and `REUSE_MAP.md` up front; collect every reviewer change into one revision, then freeze and vote once.
6. **Re-audits are targeted:** the re-audit brief lists only the open findings (with file:line) and the diff since the last commit; it does not re-read the whole work order.
7. **Reuse the same session for fixes:** send fix briefs to the same worker session; do not start a new worker per round.
8. **Tier sizing (`OWN-09`):** use Tier-S (5 AI steps) for small use-case work; Tier-F (full Q28) only for data, ACL/security, dependencies, offline, UI or gate exits. Do not run a Tier-F chain on Tier-S work.
9. **Batch independent runs:** launch independent panel votes, audits and chores together in one round, not one by one.
10. **Cheapest eligible model first** by the ladder (free, then agy, then Go, then GPT, then Claude); main-account Sonnet only as the last resort.
11. **Never skip** skills reading, the reuse/search step, family independence, or the review chain to save tokens. Savings come from rules 1 to 10 only.

## Open points for the owner
- None: approved by the owner on 2026-12-14.
- The 400k-token figure is not backed by a file in the archive; unknown until measured.
