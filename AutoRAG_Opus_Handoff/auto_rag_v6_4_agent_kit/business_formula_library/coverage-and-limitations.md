# Coverage and limitations

## HISTORICAL / NON-AUTHORITATIVE: CC/WFM reference annex

`cc-wfm-reference-annex.json` and `cc-wfm-reference-catalog.md` are a frozen copy of the Contact Center/WFM pack **v2.0** taken from `auto_Ragv5.zip`. The authoritative pack is `CX_Knowledge_Assistant_Build_Kit/domain/packs/contact_center_wfm/definitions.yaml` **v2.0.1**. Do not import formulas, targets or benchmarks from the annex without checking them against v2.0.1. Known stale items in the annex and catalog:

- Erlang C is shown with chat/video concurrency scaling and video support; v2.0.1 narrows Erlang C to voice only (`plugins/SPEC.md`).
- `FORECAST_ACCURACY` is shown as 100% minus WAPE; v2.0.1 notes WAPE is undefined at zero actuals and the result may be negative.
- Benchmark `B10` (WAPE) carries a MAPE-derived target/benchmark; v2.0.1 does not treat MAPE ranges as WAPE targets.
- The annex hash (`source_archive_sha256`) points at `auto_Ragv5.zip`, which is not in this kit, so the hash cannot be re-verified here.
- The catalog renders formulas for only 12 of the 180 KPIs (recounted: 12 KPI sections contain a `Formula:` line); the annex JSON holds formulas for all 180, so the catalog under-reports.
- `cc-wfm-crosswalk.json` mapping WFM-013 points at the answered-only service-level variant, which the pack advises against as a main KPI.

## What this release covers

The 120 standalone formula records are grouped into 15 business domains: finance and accounting; sales and marketing; human resources; contact-center workforce management; banking; operations and manufacturing; supply chain; core customer experience; telecom, fintech, insurance and food-service customer journeys; subscription services; retail; and project management. This is a deliberate starter reference, not a measured fraction of worldwide business practice.

## Explicit release checklist

| Area | Status in this release | Examples |
|---|---|---|
| Finance and accounting | Covered with common textbook examples | margins, liquidity, returns, break-even, COGS |
| Sales and marketing / Salesforce pipeline | Covered | quota attainment, pipeline coverage, conversion, acquisition and campaign ratios |
| HR and workforce | Covered | turnover, hiring, labor productivity; contact-center WFM is a deeper separate domain |
| Contact-center operations and WFM | Deepest operational coverage | forecast error/bias, service level variants, ASA, abandon, occupancy, shrinkage, adherence, Erlang-C wait probability and target staffing |
| Banking | Selected common/regulated ratios | NIM, ROAA, NPL, loan/deposit, CET1, LCR; regulatory measures are explanatory only |
| Manufacturing and operations | Selected | OEE, first-pass yield, takt, energy intensity, cost of quality |
| Supply chain and inventory | Selected | turnover, DIO/DSO/DPO/CCC, perfect order, fill rate, food loss |
| Retail | Selected | conversion, average transaction value, gross margin |
| Customer experience and user experience | Core plus selected sector journeys | task completion/time/errors, CES, CSAT, NPS; telecom, fintech, insurance and food service |
| Subscription services | Selected | MRR, ARR, recurring revenue churn |
| Project management | Selected EVM measures | schedule variance, CPI, SPI |
| Agriculture production, construction, energy generation, real estate, mining, public administration, healthcare, education, legal services, and many specialized industries | Not covered in this release beyond any cross-cutting metric | No claim of sector-specific operational completeness |

The customer-journey examples include telecom call setup, retainability/completion and care resolution; fintech transaction success, complaint timing and onboarding/authentication stages; insurance loss/combined ratios plus claim and digital first-notice journeys; and food-service order accuracy, ready time and food waste. Cross-industry UX includes task completion, time on task, task errors, customer effort, satisfaction and NPS. Contact-center WFM includes WAPE, bias, MAE/RMSE, workload, occupancy, shrinkage, ASA, abandon, service-level variants, FCR and adherence. The original source pack's 180 KPI records, 234 standard fields and 166 glossary terms are separately preserved in `cc-wfm-reference-annex.json`.

## Breadth context, not a global coverage denominator

The UN International Standard Industrial Classification (ISIC Rev. 4) provides a broad economic-activity taxonomy with 21 sections. It is a useful scope checklist, but it does not define a universal list of formulas. The ILO's *World Employment and Social Outlook: Trends 2025*, Figure 1.12, reports shares of total global employment through 2023; approximate 2023 values are services 50%, industry 23.5%, and agriculture 26%. Those are worker shares, not shares of industries, firms, or metrics.

The World Bank Enterprise Surveys manual reports 250,000+ interviews across 168 economies as of September 2025 under its methodology. A World Bank October 2026 review says the 2023–2026 cycle spans 164 economies. These are different program/cycle snapshots, not contradictory counts. The survey frame is a defined representative sample of eligible private-sector firms, not a census of all enterprises. Its formal registered firm and sector criteria mean informal, very small, public and other businesses are not represented equally.

Accordingly, no percentage claim such as “covers 70–80% of common business formulas” is made. There is no specified global denominator for “common formulas”; sector conventions, accounting rules, local regulations, units, data grain and organizational policies vary. The library aims for practical breadth and makes those choices visible.

## Known limits and exclusions

- Banking regulatory ratios are simplified explanatory records where stated; they are not compliance calculations. Capital, asset quality, liquidity and reporting definitions require jurisdiction-specific rule mapping.
- Insurance measures do not replace actuarial reserving, statutory reporting or jurisdiction-specific claims deadlines.
- Telecom network KPIs depend on ITU measurement points, timer rules, traffic scopes and release classifications.
- Survey measures such as CSAT, CES and NPS depend on exact wording, sampling, scales, response eligibility and weighting.
- Project Earned Value Management requires an approved performance measurement baseline and aligned scope.
- Food loss and food-service waste have different stages and boundaries; do not combine them without a documented method.
- Forecasting, queues, service levels and staffing depend on interval granularity, distributional assumptions, concurrency, abandonment and local operational policy. Erlang-C outputs need model-assumption checks and empirical validation.
- Formula examples demonstrate arithmetic only. They are not validation against a production dataset or evidence that an organization has instrumented the inputs correctly.
- Legal, tax, clinical, actuarial, safety-critical and product-specific KPI frameworks are not comprehensively covered.

## Scope evidence

- UN Statistics Division, [Classifications of Economic Activities](https://unstats.un.org/unsd/econstats/classifications/classifications).
- ILO, [World Employment and Social Outlook: Trends 2025](https://www.ilo.org/sites/default/files/2025-01/WESO25_Trends_Report_EN.pdf#page=31), Figure 1.12 (global employment by broad sector, percentage of total employment, 1991–2023).
- World Bank, [Enterprise Surveys Manual and Guide](https://www.worldbank.org/content/dam/enterprisesurveys/documents/methodology/Enterprise%20Surveys_Manual%20and%20Guide.pdf#page=4), introduction and scope; and [2023–2026 global cycle context](https://blogs.worldbank.org/en/opendata/celebrating-20-years-of-the-world-bank-enterprise-surveys--insig).
