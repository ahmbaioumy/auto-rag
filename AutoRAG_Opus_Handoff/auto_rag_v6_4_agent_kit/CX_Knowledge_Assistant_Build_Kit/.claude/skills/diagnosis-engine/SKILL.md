---
name: diagnosis-engine
description: Use when building or changing root-cause analysis.
---

# Diagnosis engine

**Companion installed skills:** `property-based-testing`, `python-testing-patterns`.

## `plugins/SPEC.md` I/O & core/pack boundary
1. **Core (domain-agnostic):** evaluate pack triggers, call plugins in `diagnosis.checks` using the `plugins/SPEC.md` I/O contract, sum effects in the pack's `effect_unit`, rank, report what was normal, attach evidence, and fill templates.
2. **Domain-word purity test:** assert zero domain-specific words (e.g., WFM/contact-center terms) appear in core diagnosis modules.
3. **Pack content:** thresholds, checks, and plugins (`wfm.driver_decomposition`, `wfm.backlog_flow`, `wfm.erlang_c` for CC/WFM).

## Claim levels, maths, safety limits & deterministic checks
4. **Three questions & safety limits (`docs/DIAGNOSTIC_VALIDATION.md:83-85`):**
   - **(A)** utilisation = volume + AHT + planning gap + attendance gap (exact ln identity); **(B)** planning vs attendance.
   - **(C) Voice service-level impact (post-G4 Shapley counterfactual, D18):** Erlang C ignores abandonment; **poor-fit ranking-only rule:** when `|model - observed| > 10` percentage points, report **ranking only**, state `"model fit poor under overload"`, and give **no point figures**.
   - **Queueing exclusions:** never apply a queueing model to **chat/messaging** (use empirical isotonic curve only with `>= 4 weeks` of history; otherwise report questions A and B only) or **email/back office** (no service-level impact estimate; use backlog flow only).
5. **L1/L2/L3 promotion & data-quality-cap rules:** L1 correlation, L2 contribution, L3 corroborated (contribution + overlapping evidence). Never say "root cause" or "proven"; any data-quality warning caps claims at **L1**.
6. **RC1–RC5 deterministic fixture checks:** verify RC1–RC5 rank the planted driver first at L3 (`planted_problems.md`, `docs/DIAGNOSTIC_VALIDATION.md`) with identical outputs on repeated runs; the model only words the deterministic result.
