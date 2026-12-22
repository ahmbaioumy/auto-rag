# WO-G9-R3 STAMP
PM (gates PM, Opus) approves WO-G9-round3-plan.md (v2 + verify minors) for implementation, 2026-12-22.
Plan sha256: 75bd675436f37b2f3f43ed0d69e255da7ba4f899ae9162afc1ce632953910b9e
Base: g9-build b5084bb. Reviews: v1 Neon FAIL; v2 Neon verify PASS (3 minors fixed here).
Rulings: top PM 2026-12-22 (recovery code, audit fields, SEC-11/12/13 texts, the S-B2 anchor, no UI barrier, 7 added rows, G5 audit line without sort_keys).
Conditions: code starts only after the G9 gate parts on b5084bb are reported; tests first; existing refusal tests never weakened; PROCESS RULE 2; mutation rule (named test + expected assertion).

Amendment 2026-12-22 (Dr.RAG audit 21): rows 17 (resolver binding, tests a-d with the real LoopbackForwarder) and 18 (the data-folder ACL read) added; BL-G9-05 closed with the probe evidence; BL-G9-07 reduced to the second-account proof. Neon check PASS (2 minors applied). Plan sha256: 711b8f05fc012326272981b1343592cc6b77fa84f97b57cc232e538bf60ad895.

G9 PM stamp 2026-12-22 22:43: "rows 1-4 design v3 3a55bf9 approved for build".
