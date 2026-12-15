# WO-G1 START STAMP — APPROVED (2026-12-15)
Judge: Opus (PM). Plan: WO-G1-plan.md, SHA-256 9b7d5835d5e039baa6ff540cc7843430eab2fb530f690bcbdf961d3dfa671a9e (frozen; any change needs a new review + stamp).
Tier: Tier-F (dependencies, offline, security, CI). Committee (2 seats, owner rule "2 enough"): seat A technical_reuse = agy Neon — approve (rev 2); seat B security_offline = GPT Sol — approve (rev 2). Round 1: A approve_with_changes, B reject; rev 1: both approve_with_changes; rev 2: both approve.
PM rulings: G1 EXIT stays HOLD until OWNER-SQL-01 (live read-only SQL test) and OWNER-CI-01..03 (private repo, OK before first push, runner choice) are done; model swap uses the one staged GGUF on two loopback ports; python-tds allowed only behind a disabled flag until the live proof passes; C3 trust closure PENDING (OWNER-C3-01), company routes locked.
Execution: steps 1–13 in turns W1–W10 as planned; no push, no live SQL, no new model download without owner OK.
