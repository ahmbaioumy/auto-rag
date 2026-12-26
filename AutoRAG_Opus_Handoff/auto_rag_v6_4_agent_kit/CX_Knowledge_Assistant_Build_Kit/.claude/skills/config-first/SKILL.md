---
name: config-first
description: Use whenever code needs a value, threshold, path, address, schedule, label or prompt.
---

# Config first

**Companion installed skills:** `spec-to-code-compliance`, `property-based-testing`.

## Schema-key & UI rules
1. **Schema-key checklist:** never write a literal for anything a company might change. Add a key to `config/config.schema.yaml` with `type`, `default`, `range`/`allowed`, `tier` (Basic/Advanced), `help`, and `screen`.
2. **Single config service:** read values only via `engine/config.py`, never `os.environ` or module constants. User-facing strings live in `config/strings.en.yaml`.
3. **Admin screen:** every new key gets a field with help text, scope/effect, and a Reset to default button.
4. **Allowed constants:** only mathematical constants and protocol facts (e.g., seconds per hour). Read `config/v6-defaults.json` and `docs/V6_REQUIREMENTS_TRACEABILITY.md` before proposing values.

## Safety floors & verification
5. **Hardcoded safety floors (not ordinary toggles):** enforce deny-by-default ACLs, read-only source access, no external AI, and 100% offline default (P1) in code.
6. **Invalid-save negative tests:** validate on load and save; test out-of-range, wrong-type, and safety-floor-violation saves to confirm rejection with a plain message naming the field.
7. **CI literal-scan check:** scan changed modules for hardcoded thresholds, URLs, paths, or prompts outside `config/`.
