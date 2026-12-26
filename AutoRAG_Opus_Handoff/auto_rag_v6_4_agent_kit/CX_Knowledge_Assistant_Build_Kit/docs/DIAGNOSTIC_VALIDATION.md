# Diagnostic validation (Contact Center/WFM pack)

**Precedence:** ranks below `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md`. Shapley maths are deferred beyond G4 (D18); generic decompositions come first.

**Status:** specification (v3.2) and pre-build verification of the maths. The figures below were computed on the POC data during this review. **Nothing here is implemented**; the plugins do not exist yet.

## 1. Which calculation supports which channel

| Channel / operating model | Erlang C staffing (`wfm.erlang_c`) | Driver analysis | Notes |
| --- | --- | --- | --- |
| Inbound voice, single skill | **Supported** | Model-free decomposition + Erlang counterfactual (Shapley) | Classic M/M/N assumptions; see limits below |
| Inbound voice, multi-skill / overflow | **Approximate**; labelled | Model-free decomposition only | Erlang C ignores skill routing |
| Chat with concurrency > 1 | **Not supported** | Model-free decomposition only | Dividing AHT by concurrency is not a valid queueing model: handle time stretches as concurrency rises, chat slots are not independent servers, and customers pause. Required staff comes from the WFM data (`required_agents`), not from this plugin |
| WhatsApp / messaging (asynchronous) | **Not supported** | Model-free decomposition only | Sessions span hours; there is no "wait for answer" in the Erlang sense |
| Email, complaints, back office | **Not supported** | `wfm.backlog_flow` | Workload and backlog model, not a queue |
| Outbound | **Not supported** | Not in POC | Dialler models differ |

Unsupported calls raise `UnsupportedModelError` with a plain message ("Staffing requirement for chat is not calculated; using the WFM plan instead"). They never return a number.

**Correction to v3.0:** `plugins/SPEC.md` previously applied Erlang C to chat by dividing AHT by concurrency, and the POC generator used the same shortcut to create chat data. That makes chat tests circular (the plugin would agree with the generator, not with reality). v3.1 removes chat from Erlang C; chat diagnosis uses the model-free method only.

## 2. Erlang C assumptions and limits

- Random (Poisson) arrivals within the interval; exponential handle times; agents interchangeable; first come first served.
- **No abandonment and no retrials.** When abandons are high, Erlang C overstates the staff needed and understates service at a given staffing. Erlang A (with patience) is deferred; answers say "Erlang C (no abandonment)".
- **Steady state within each interval.** Calculated per interval with that interval's length; never on daily totals.
- **Interval duration:** traffic A = volume × AHT ÷ interval seconds, with volume and AHT from the same interval. Mixing a daily volume with a half-hour length is refused.
- Service level SL(N) = 1 − P(wait) × e^(−(N − A) × T ÷ AHT); ASA = P(wait) × AHT ÷ (N − A); occupancy = A ÷ N.
- N must be greater than A; otherwise SL = 0 and ASA is unbounded, returned as "unstable", never as a number.

## 3. Independent reference check (done in this review)

The generator's Erlang C (Erlang B recursion) was compared with an independent direct-formula implementation in exact rational arithmetic:

| Volume / 30 min | AHT (s) | Target | N | P(wait) generator | P(wait) exact | Difference | SL | ASA (s) | Occupancy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 300 | 80/20 | 21 | 0.231821 | 0.231821 | 1.4e-16 | 82.63% | 16.05 | 79.37% |
| 250 | 360 | 90/15 | 60 | 0.117302 | 0.117302 | 6.9e-17 | 92.27% | 4.22 | 83.33% |
| 20 | 420 | 85/20 | 8 | 0.122838 | 0.122838 | 4.2e-17 | 89.52% | 15.48 | 58.33% |

The chat row from v3.0 (60 chats, 600 s, concurrency 2) is removed from the reference vectors: the arithmetic matches but the model is not valid (section 1).

The plugin, when built, must match an implementation written separately by the QA agent (not copied from the generator) **and** these vectors.

## 4. Driver analysis (revised in v3.2)

Three different questions, answered separately and never mixed in one ranking:

| Question | Measure | Unit | Channels |
| --- | --- | --- | --- |
| A. Why was the operation more loaded than planned? | Utilisation decomposition | ln-ratio | All real-time (voice, chat, messaging) |
| B. Was the gap in the plan or in attendance? | Planning gap and attendance gap (parts of A) | ln-ratio and agent-intervals | All |
| C. How much service level did each driver cost? | Counterfactual SLA impact | SL points (estimate) | Voice (model); chat and messaging only with an empirical curve; email none |

### A and B: utilisation decomposition (exact, model-free)

Load per available agent relative to what the plan needed:

ρ_actual ÷ ρ_required = (V_a ÷ V_f) × (H_a ÷ H_f) × (R ÷ S) × (S ÷ L)

where V = contacts, H = handle time (volume-weighted), R = required agents, S = scheduled agents, L = logged-in agents, all summed over the affected window. Taking logs gives four terms that **add up exactly**: volume, AHT, planning gap ln(R ÷ S) and attendance gap ln(S ÷ L). Because they are additive parts of one quantity, comparing them is mathematically valid. v3.1 compared three of these terms and left out the planning gap; that was incomplete, though not wrong for ranking.

Verified on the POC data (identity holds to 1e-6 in every case):

| Problem | Volume | AHT | Planning gap ln(R/S) | Attendance gap ln(S/L) | Sum = ln(ρ_a/ρ_req) |
| --- | --- | --- | --- | --- | --- |
| P1 Prestige 26 Nov 10:00-17:00 | −0.031 | +0.008 | −0.149 | **+0.629** | +0.458 |
| P2 Consumer EN 18 Nov 09:00-11:00 | **+0.464** | +0.011 | −0.089 | +0.054 | +0.439 |
| P3 Consumer AR 24 Nov 13:00-18:00 | −0.010 | **+0.361** | −0.061 | +0.054 | +0.343 |
| P4 Chat 16 Nov all day | **+0.305** | −0.012 | −0.217 | +0.042 | +0.119 |

A negative planning gap means more agents were scheduled than required (a cushion). For P4 the cushion absorbed most of the volume surge in utilisation terms, yet service level still fell to 54.8%; that is why question C is separate.

**Timing:** window totals hide staff in the wrong half hours. The plugin also reports the decomposition per interval and a timing residual (sum of interval terms minus the window terms). A large residual is reported as "intraday mismatch", a driver in its own right.

**Limits:** utilisation is a load measure, not service level. Service level reacts non-linearly to utilisation (slowly at low load, sharply near full load), so an equal ln-ratio does not mean an equal service-level cost.

### C: counterfactual service-level impact (estimate, not causation)

"What would service level have been if only this driver had matched the plan?"

- **Voice:** recompute per interval with Erlang C, setting each driver (volume, AHT, staffing) to its plan value in every combination, and split the difference with Shapley weights (order-independent). Results are **model estimates**.
- **Model-fit check (verified):** Erlang C ignores abandonment, so under heavy overload it predicts far worse service than observed. On P1 it predicts 8.7% against an observed 21.3%; on P2 0.4% against 10.0%; on P3 0.0% against 9.6%. The ranking is still right (P1 staffing −90.0 points; P2 volume −84.7; P3 AHT −84.5), but the absolute points are not trustworthy. Rule: when |model − observed| > 10 points, the answer reports the ranking only, says "model fit poor under overload", and gives no point figures.
- **Chat and messaging:** no queueing model. If at least 4 weeks of history are available, fit an empirical, monotonic curve of service level against utilisation for that queue (isotonic regression on past intervals) and read the counterfactual from it, with a range from resampling. Otherwise, no service-level impact is reported. The POC has under 4 weeks, so chat answers report question A and B only.
- **Email and back office:** service level impact is not estimated; backlog flow (section 6) applies.

Counterfactuals are what-if estimates under a model or historical pattern. They support contribution claims (L2) and, with evidence, L3. They never prove causation.

## 5. Correlation, contribution and causation

The system must not call the largest driver "the root cause". It uses four levels and words each answer by the highest level reached:

| Level | Meaning | Wording allowed |
| --- | --- | --- |
| L1 Correlation | Two series moved together | "coincided with" |
| L2 Contribution | Decomposition attributes a share of the change to a driver | "the largest contributing driver was ..." |
| L3 Corroborated explanation | L2 **plus** independent evidence that overlaps in time and fits the mechanism: absence records for a staffing gap; IVR containment drop or a campaign for volume; a system degradation event or slow-system notes for AHT | "the main contributing driver was ..., supported by ..." |
| L4 Demonstrated causation | Controlled comparison or confirmed by a person | Not claimed by the system; the admin can record a confirmed cause |

Rules:
- A driver is reported only if its effect exceeds the materiality threshold in the pack (`diagnosis.materiality`, default 0.10 in ln-ratio, about 10%).
- Data-quality warnings cap the answer at L1.
- If the largest driver has no corroborating evidence, the answer says so ("largest contributor, no supporting record found").
- All five planted problems are designed to reach L3; golden answers RC1-RC5 now say "main contributing driver ... supported by ...".

## 6. Backlog flow (email, complaints)

- Identity check: closing = opening + received − handled, every day; a break is a data-quality warning.
- Demand effect = Σ(received − baseline received); capacity effect = Σ(baseline handled − handled); baseline = same weekdays in the previous 4 weeks.
- P5 (19-26 Nov): received 7,471 vs handled 4,841; both effects positive; corroborated by annual-leave records (L3).

## 7. Edge-case tests (E14, zero failures)

| ID | Case | Expected |
| --- | --- | --- |
| DV-01 | Volume 0 | 0 agents, SL 100%, ASA 0 |
| DV-02 | Threshold 0 s | SL = 1 − P(wait) (0.7682 for 100 calls, 300 s, 21 agents) |
| DV-03 | N ≤ A | "unstable": no SL or ASA number |
| DV-04 | Target 100% | Refused (unreachable under Erlang C) |
| DV-05 | Large traffic (A > 500) | No overflow; result matches exact reference |
| DV-06 | Fractional logged-in agents | Plugin takes whole agents; caller states rounding |
| DV-07 | Chat or messaging channel | `UnsupportedModelError` |
| DV-08 | Daily volume with interval length | Refused |
| DV-09 | Shapley symmetry | Swapping factor order gives the same split |
| DV-10 | Log decomposition identity | ln(workload ratio) = ln(volume ratio) + ln(AHT ratio) within 1e-9 |
| DV-11 | No driver above materiality | Answer says no material driver |
| DV-12 | Largest driver without evidence | Answer stays at L2 wording |
| DV-13 | Data-quality warning present | Answer capped at L1 |
| DV-14 | Backlog identity broken | Data-quality warning; no cause named |
| DV-15 | Four-term identity | volume + AHT + planning gap + attendance gap = ln(ρ_actual ÷ ρ_required) within 1e-9 |
| DV-16 | Voice counterfactual on P1-P3 | Ranking as in section 4 C; Shapley contributions sum to model SL(actual) − model SL(plan) |
| DV-17 | Model fit poor (> 10 points) | Ranking only, no point figures, warning shown |
| DV-18 | Chat with under 4 weeks of history | No service-level impact estimate; utilisation decomposition only |
| DV-19 | Staff in the wrong half hours, totals on plan | Timing residual reported as intraday mismatch |

## 8. Known limits of the POC evidence

The POC data was generated with the same voice model being tested. Passing these tests proves the software computes what the specification says, not that the specification matches a real contact center. Real-data validation after the POC, on company data, compares diagnoses with past incidents your team already explained.
