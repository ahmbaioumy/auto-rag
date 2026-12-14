---
name: local-llm-ops
description: Use when working on the model runtime, model slot, prompts, bake-off or model swaps.
---

# Local LLM operations

**Companion installed skills:** `llm-evaluation`, `python-background-jobs`.

## Loopback runtime & offline provenance (D-REUSE-04 / Q26a / P1)
1. **Runtime:** user-supplied loopback `llama.cpp` `llama-server` on `127.0.0.1` (or user-started LM Studio OpenAI-compatible loopback endpoint). Never bundle a runtime inside the core exe, never download weights at runtime, and enforce `HF_HUB_OFFLINE=1`.
2. **Loopback & zero-egress test:** bind/allow-list `127.0.0.1` only (no CORS, tools disabled); verify no outbound network calls and reject any non-loopback endpoint.
3. **Artifact & checksum check:** stage GGUF weights once with pinned SHA-256 and model licence; verify checksum at import and every load.

## Prompts, structured output & swap contract
4. **Prompts & config:** version prompts in `config/prompts/*.md` (none in code); read temperature and context caps from config.
5. **JSON-schema / GBNF retry & refusal:** the model never calculates answer numbers; enforce JSON-schema/GBNF constrained output for tool/intent plans, retry once on invalid output, then refuse safely.
6. **Timeout & queue handling:** enforce request timeouts and bounded queue backpressure; surface clear status rather than hanging.
7. **Model swap & bake-off:** keep semantic IDs/provenance independent of weights; rebuild only model-specific vectors when embedding contracts change; record bake-off results (Arabic-in-data, tok/s, RAM) in an ADR.
