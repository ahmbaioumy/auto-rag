# Auto-discovery feasibility probe (evidence, not product code)

**Question tested:** can the structure and maths of an unknown database be discovered from the data alone, with no domain pack, no name dictionary and no LLM?

**Run (11 Dec 2026):** `python3 -I poc/feasibility/auto_discovery_probe.py poc/database/cc_poc_variant_reference.sqlite poc/retail_minimal/retail_minimal.sqlite`. It took 2.3 s. Full output: `probe_output.txt`.

The variant database was used on purpose. Its table and column names are cryptic (`ACD_HH_STATS`, `CALLS_OFF`, `SKL_ID`, `WFM_GRP`), so the names give the probe nothing. The checks use only values. Names are printed but never used.

## Results against the answer key (`poc/database/poc_data_map.yaml`)

| What was discovered automatically | Result | Correct? |
| --- | --- | --- |
| Table grain (unique key), 14 tables | 11 matched the key. 3 are ambiguous from data alone: 4 incident rows, 3 target rows covering one month, and the email table, which holds only one queue so "day × queue" looks like "day". | 11/14 |
| Joins, including keyless ones | 6 of 7 entity joins found, including `WFM_GRP → tbl_Skill_Master.WFM_MAP` (different names, no SQL key). Missed: email backlog → queue, because that table holds one queue only. Calendar joins (every fact date → `ref_cal`) were excluded from the test by design. Retail: 4 links reported, 2 of them spurious (tiny tables). | 6/7 CC; retail precision 50% |
| Sum identities (auto validation rules) | `CALLS_OFF = CALLS_ANS + CALLS_ABN`; `IVR_IN = IVR_SELF + IVR_XFER + IVR_DROP` | Correct |
| Flow identity | `BKLG_CLOSE = BKLG_OPEN + RCVD − HNDL` (found in 4 equivalent forms; needs canonicalising) | Correct |
| Stock (semi-additive) measures | `BKLG_CLOSE(t) = BKLG_OPEN(t+1)` → backlog is a level: take the last value, never sum | Correct. This is the trap that gives 13,702 instead of 2,884 when summed. |
| Time columns | Found in every fact table, including the `YYYY-MM` month format | Correct |
| Level-type measures (must not be summed) | **Not detected.** REQ_FTE, SCH_FTE, STAFFED_AVG, FC_AHT, OLDEST_HRS and CSAT were classed as plain measures. Summing gives 420 vs 8.75 (REQ_FTE), 409.5 vs 8.53 (STAFFED_AVG), 17,280 vs 360 (FC_AHT). | Missed |
| Sample tables | **Not detected.** CONTACT_DETAIL (38 rows vs 1,192 offered) was not flagged as a sample. | Missed |

## What the data alone could NOT tell (honest limits)

- **Business links with no shared values.** "The IVR feeds queues Q02 and Q03" cannot be found. Correlating IVR transfers with each queue's offered calls gave 0.977–0.993 per half-hour for all queues, because they share the same daily pattern. → This must come from a document or one admin question.
- **Very small or single-valued tables** (3–4 rows, or one queue only) allow accidental keys and links. → Needs a second signal: name meaning from the LLM, or a larger sample after refresh.
- **Definitions that are policy, not data**: several service-level formulas fit the same data (Prestige on 26 Nov: 61.2, 64.4, 68.0 or 73.1); abandon rate 16.2 vs 11.9. → From view/report SQL or authoritative documents first; else assumed, labelled with the alternative value, and asked once.
- **Caveat:** one synthetic dataset where identities are exact by construction. Dirty and real-structure data are tested in the spike (held-out sets).

## Conclusion

Joins, grains, sum and flow identities and stock levels can be found from data evidence. Level-type measures, sample tables and policy definitions cannot be settled by these rules alone. So v5.1 makes "do not sum" the default, checks coverage to detect samples, takes definitions from view/report SQL and authoritative documents, and labels everything that is not proven. The v5 design does exactly this: it builds automatically and verifies by data. It uses the LLM only to name things and to settle ambiguities. It asks a short, ranked list of exception questions, and nothing blocks chat while they are open. See `docs/AUTO_RAG_ARCHITECTURE_v5.md`.

This probe is a throwaway script. The product will implement these rules properly, with thresholds from config and with tests.
