# Contact Center / WFM pack plugins: specification (pack 2.0)

Plugins hold domain logic YAML cannot express. They run in a worker process under `docs/PLUGIN_SECURITY_MODEL.md`. Inputs and outputs are JSON-serialisable; no database, file, network or model access. Validation and limits: `docs/DIAGNOSTIC_VALIDATION.md`.

## wfm.erlang_c (voice only)

`required_agents(volume, aht_sec, threshold_sec, target_sl, interval_sec, channel) -> {agents, traffic_erlangs, service_level, asa_sec, p_wait, occupancy, model: "erlang_c_no_abandon"}`

- Supported: `channel = Voice`, single-skill. Any other channel raises `UnsupportedModelError` (chat concurrency, messaging, email are not Erlang C problems).
- Traffic A = volume × aht_sec ÷ interval_sec, all from the same interval.
- P(wait) by Erlang C; SL(N) = 1 − P(wait) × e^(−(N − A) × threshold ÷ AHT); ASA = P(wait) × AHT ÷ (N − A); occupancy = A ÷ N.
- Returns the smallest whole N > A with SL(N) ≥ target. Volume 0 → 0 agents. Target ≥ 100% → `PluginInputError`. N ≤ A in evaluation calls → status "unstable", no SL or ASA number.

## wfm.driver_decomposition

`decompose(window) -> {utilisation: {volume, aht, planning_gap, attendance_gap, total, timing_residual}, per_interval: [...], sla_impact: {method, points | null, ranking, model_fit} | null, material: [...], claim_level}`

Output names used by `definitions.yaml` diagnosis `effect_field` (dotted paths into the `decompose` result): `utilisation.volume`, `utilisation.aht`, and for the staffing check both `utilisation.planning_gap` and `utilisation.attendance_gap`. The older names `volume_effect`, `aht_effect`, `staffing_effect` are retired. Signatures here are the single reference; `docs/DOMAIN_PACK_CONTRACT.md` section 5 mirrors them.

1. **Utilisation decomposition (all real-time channels, exact):** volume = ln(ΣV_a ÷ ΣV_f); AHT = ln(H_a ÷ H_f) with volume-weighted AHT; planning gap = ln(ΣR ÷ ΣS); attendance gap = ln(ΣS ÷ ΣL). The four terms sum to ln(ρ_actual ÷ ρ_required). Also per interval, with a timing residual.
2. **Service-level impact:** voice = Erlang C counterfactual with 3-factor Shapley (volume, AHT, staffing) and a model-fit check (ranking only when |model − observed| > 10 points); chat and messaging = empirical monotonic curve when at least 4 weeks of history exist, else `null`; never a queueing model for chat or messaging.
3. Terms below `diagnosis.materiality` are not material. `claim_level` is L2; the core raises it to L3 only with corroborating evidence.

## wfm.backlog_flow (email, complaints)

`analyse(days, baseline_days) -> {demand_effect, capacity_effect, net_flow_by_day, identity_ok, claim_level}`
- demand_effect = Σ(received − baseline received); capacity_effect = Σ(baseline handled − handled).
- identity_ok false → data-quality warning, no driver named.

## Reference test vectors

### Erlang C (voice, half-hour interval). Cross-checked against an exact rational implementation (difference below 1e-15)

| Volume | AHT (s) | Threshold (s) | Target | Required agents | SL at N | ASA (s) | P(wait) | Occupancy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 300 | 20 | 80% | 21 | 82.63% | 16.05 | 0.2318 | 79.37% |
| 250 | 360 | 15 | 90% | 60 | 92.27% | 4.22 | 0.1173 | 83.33% |
| 20 | 420 | 20 | 85% | 8 | 89.52% | 15.48 | 0.1228 | 58.33% |

Tolerance: agents exact; SL ±0.01 points; ASA ±0.01 s.

### Driver decomposition on the POC planted problems (verified in review v3.2)

| Problem | Volume | AHT | Planning gap | Attendance gap | Largest material term |
| --- | --- | --- | --- | --- | --- |
| P1 Q01 26 Nov 10:00-17:00 | −0.031 | +0.008 | −0.149 | +0.629 | Attendance gap |
| P2 Q02 18 Nov 09:00-11:00 | +0.464 | +0.011 | −0.089 | +0.054 | Volume |
| P3 Q03 24 Nov 13:00-18:00 | −0.010 | +0.361 | −0.061 | +0.054 | AHT |
| P4 Q05 16 Nov all day | +0.305 | −0.012 | −0.217 | +0.042 | Volume |

Voice service-level counterfactual (Erlang C, Shapley, SL points; model fit poor, so ranking only in answers): P1 staffing −90.0, volume +0.8, AHT 0.0; P2 volume −84.7, staffing −6.6, AHT −2.3; P3 AHT −84.5, staffing −7.2, volume +0.2. Tolerance ±0.005 (ln), ±0.5 points.

Edge cases DV-01 to DV-19 are in `docs/DIAGNOSTIC_VALIDATION.md`.


## Addendum (WO-B2a implementation contract)

### `wfm.erlang_c`
- `required_agents(..., *, volume_interval_sec=None)`: optional keyword `volume_interval_sec` defaults to `interval_sec`. If provided and `volume_interval_sec != interval_sec` (for example, daily volume passed with a half-hour interval), raises `PluginInputError`.
- `evaluate(volume, aht_sec, threshold_sec, agents, interval_sec, channel, *, volume_interval_sec=None) -> {status, agents, traffic_erlangs, service_level, asa_sec, p_wait, occupancy, model}`:
  - `agents` must be a non-boolean integer `>= 0` (`PluginInputError` otherwise).
  - `volume == 0` returns `status: "ok"`, `traffic_erlangs: 0.0`, `service_level: 1.0`, `asa_sec: 0.0`, `p_wait: 0.0`, `occupancy: 0.0`.
  - When `volume > 0` and `agents <= traffic_erlangs` (including `agents == 0`), returns `status: "unstable"` with `service_level`, `asa_sec`, `p_wait`, and `occupancy` set to `null`.
- Numerical limits: enforces `MAX_TRAFFIC_ERLANGS = 100000` and `MAX_AGENTS = 1000000` (keeping `A = 1000` and `A = 10000` fast and exact while rejecting extreme workloads well within `timeout_ms: 2000`). For `volume > 0`, if any reciprocal or intermediate (`workload`, `traffic_erlangs`, Erlang B reciprocal/probability, `p_wait`, `asa_sec`, `occupancy`, or SL exponent/decay) becomes non-finite or underflows to zero so that `P(wait)` or `ASA` lose numerical meaning, raises `PluginInputError`.

### `wfm.driver_decomposition`
- Input `window`: `{channel, materiality, intervals: [{offered, forecast_volume, aht, forecast_aht, required_agents, scheduled_agents, logged_in_agents}, ...]}`. All seven interval fields are strictly positive finite numbers; `materiality` is passed in from `definitions.yaml` and must be a positive finite number. `channel` must be in `[Voice, Chat, WhatsApp]` (`UnsupportedModelError` otherwise).
- Output adds `sla_impact_note: "deferred per D18"` alongside `sla_impact: null`.
- `timing_residual` formula (v5): `timing_residual = sum_i(w_i * |total_i - window_total|)`, where `w_i = (offered_i * aht_i) / sum(offered * aht)` is the interval workload share (weighted mean absolute deviation). When `timing_residual >= materiality`, `"intraday mismatch"` is appended to `material`. This is a dispersion **signal** (`claim_level <= L2`), not proof of misallocated staff — intraday demand shifts (e.g. volume arriving in different half hours than forecast under flat staffing) also trigger `"intraday mismatch"`. The four window terms (`volume`, `aht`, `planning_gap`, `attendance_gap`) still satisfy the exact DV-15 identity `sum = total = ln(rho_actual / rho_required)`.

### `wfm.backlog_flow`
- Input `days` and `baseline_days`: non-empty contiguous chronological sequences (for example, `baseline_days` is 28 consecutive prior days, not pre-filtered to window weekdays) of `{channel, weekday, opening_backlog, received, handled, closing_backlog}`. Every row must carry `channel` (all rows across both lists share a single channel in `[Email, Complaint]`; `PluginInputError` if missing/mixed, `UnsupportedModelError` if unsupported) and `weekday` (non-boolean integer in `0..6`, Monday=0; `PluginInputError` otherwise).
- Validation order and `identity_ok`: per-row identity (`closing_backlog = opening_backlog + received - handled` within `1e-6`) AND day-to-day chain continuity (`closing_backlog[i] == opening_backlog[i+1]` within `1e-9` relative) on both `days` and `baseline_days` run **before** missing-weekday validation. Any failure sets `identity_ok: false`, `demand_effect: null`, `capacity_effect: null`, `claim_level: "L1"`, and a plain-language `warning` naming no driver.
- Weekday-matched baseline (when `identity_ok` is `True`): for each day in `days`, expected received and handled are the baseline mean for that day's `weekday` (`demand_effect = sum(days.received) - sum_d mean(baseline.received | weekday=d.weekday)`, `capacity_effect = sum_d mean(baseline.handled | weekday=d.weekday) - sum(days.handled)`). Any window `weekday` absent from `baseline_days` raises `PluginInputError`.

### Fail-closed finiteness (all plugins)
- All three plugins validate that every intermediate and output number is finite (no `NaN`, `inf`, or uncaught `OverflowError`); any overflow, numerical underflow that invalidates outputs, or non-finite result raises `PluginInputError` with a plain-language message.
