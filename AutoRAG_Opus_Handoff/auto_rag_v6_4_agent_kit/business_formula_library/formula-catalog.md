# Business Formula Library — Offline Catalog

Version: 0.1.0 | Formula records: 120

This human-readable catalog is an offline view of formula-library.json. Proposed definitions are operational starting points, not universal standards. See coverage-and-limitations.md and update-and-import.md. Original contact-center reference: cc-wfm-reference-catalog.md and cc-wfm-reference-annex.json.

## Banking

### BNK-001 — Net interest margin

Net interest income earned relative to average interest-earning assets.

Formula: (interest_income - interest_expense) / average_interest_earning_assets  
Unit / grain: ratio; institution × reporting period  
Evidence: source_defined  
Sources: [FED-NIM](https://www.federalreserve.gov/econres/notes/feds-notes/is-this-time-different-how-are-banks-performing-during-the-rir-increases-compared-to-2004-2006-20240412.html)

### BNK-002 — Return on average assets

After-tax net income relative to average assets.

Formula: after_tax_net_income / average_total_assets  
Unit / grain: ratio; institution × reporting period  
Evidence: source_defined  
Sources: [FED-ROAA](https://www.federalreserve.gov/publications/files/bhc-4000.pdf#page=19)

### BNK-003 — Nonperforming loan ratio

Nonperforming loans as a share of gross loans; classification depends on jurisdiction and reporting basis.

Formula: nonperforming_loans / gross_loans  
Unit / grain: ratio; lender × reporting date  
Evidence: proposed_operational_definition  
Sources: [BIS-LCR](https://www.bis.org/committees/bcbs/basel-framework/standard/lcr?allChapters=true)

### BNK-004 — Loan-to-deposit ratio

Loans relative to customer deposits, a common balance-sheet funding indicator.

Formula: net_loans / customer_deposits  
Unit / grain: ratio; institution × reporting date  
Evidence: proposed_operational_definition  
Sources: [BIS-LCR](https://www.bis.org/committees/bcbs/basel-framework/standard/lcr?allChapters=true)

### BNK-005 — Common equity tier 1 ratio

CET1 capital relative to risk-weighted assets under the applicable capital rule.

Formula: CET1_capital / risk_weighted_assets  
Unit / grain: ratio; regulated bank × reporting date  
Evidence: source_aligned_regulatory  
Sources: [BIS-CAP-RWA](https://www.bis.org/committees/bcbs/basel-framework/standard/rbc?allChapters=true)

### BNK-006 — Liquidity coverage ratio

High-quality liquid assets divided by net cash outflows under the Basel 30-day stress scenario.

Formula: HQLA / net_30_day_cash_outflows  
Unit / grain: ratio; regulated bank × reporting date  
Evidence: source_defined_simplified  
Sources: [BIS-LCR](https://www.bis.org/committees/bcbs/basel-framework/standard/lcr?allChapters=true)

## Contact Center Wfm

### WFM-001 — Forecast WAPE

Total absolute forecast error as a share of total actual volume across intervals.

Formula: Σ_t abs(forecast_t - actual_t) / Σ_t actual_t  
Unit / grain: ratio; interval series × queue/channel  
Evidence: source_defined  
Sources: [DING-KOOLE-WAPE](https://research.vu.nl/files/161505260/optimal_call_center_forecasting_and_staffing.pdf#page=8), [INFORMS-WFM](https://pubsonline.informs.org/doi/10.1287/stsy.2021.0008)

### WFM-002 — Forecast bias (volume-weighted)

Signed forecast error relative to actual volume; positive means over-forecast in this convention.

Formula: Σ_t (forecast_t - actual_t) / Σ_t actual_t  
Unit / grain: ratio; interval series × queue/channel  
Evidence: proposed_operational_definition  
Sources: [DING-KOOLE-WAPE](https://research.vu.nl/files/161505260/optimal_call_center_forecasting_and_staffing.pdf#page=8)

### WFM-003 — Mean absolute error

Average absolute forecast error per interval.

Formula: Σ_t abs(forecast_t - actual_t) / number_of_intervals  
Unit / grain: contacts/interval; interval series × queue/channel  
Evidence: proposed_operational_definition  
Sources: [INFORMS-WFM](https://pubsonline.informs.org/doi/10.1287/stsy.2021.0008)

### WFM-004 — Root mean squared forecast error

Square root of mean squared interval forecast errors; larger errors receive greater weight.

Formula: sqrt(Σ_t (forecast_t - actual_t)^2 / number_of_intervals)  
Unit / grain: contacts/interval; interval series × queue/channel  
Evidence: proposed_operational_definition  
Sources: [INFORMS-WFM](https://pubsonline.informs.org/doi/10.1287/stsy.2021.0008)

### WFM-005 — Offered workload (Erlangs)

Forecast contact volume times average handling time divided by interval duration.

Formula: forecast_contacts * average_handle_seconds / interval_seconds  
Unit / grain: Erlangs (dimensionless offered workload); interval × queue/channel  
Evidence: source_aligned  
Sources: [ERLANG-C-PAPER](https://advances.vsb.cz/data/articles/2011/Vol%209%2C%20No%201/Electrical%20and%20Electronic%20Engineering/Erlang%20C%20Formula%20and%20its%20Use%20in%20the%20Call%20Centers.pdf#page=1)

### WFM-006 — Workload hours

Estimated total handling workload in hours.

Formula: forecast_contacts * average_handle_seconds / 3600  
Unit / grain: hours; interval × queue/channel  
Evidence: source_aligned  
Sources: [ERLANG-C-PAPER](https://advances.vsb.cz/data/articles/2011/Vol%209%2C%20No%201/Electrical%20and%20Electronic%20Engineering/Erlang%20C%20Formula%20and%20its%20Use%20in%20the%20Call%20Centers.pdf#page=1)

### WFM-007 — Average handle time

Total talk, hold, and after-contact work time divided by handled interactions.

Formula: total_handle_seconds / handled_interactions  
Unit / grain: seconds/contact; interval × queue/channel  
Evidence: source_defined  
Sources: [GENESYS-AHT](https://en.docs.genesys.com/Documentation/WM/latest/Admin/Config)

### WFM-008 — Occupancy (interval basis)

Contact handling time divided by logged-in available time across agents.

Formula: (talk_seconds + hold_seconds + after_contact_seconds) / (logged_in_agents * interval_seconds)  
Unit / grain: ratio; interval × queue/channel  
Evidence: source_aligned  
Sources: [GENESYS-AHT](https://en.docs.genesys.com/Documentation/WM/latest/Admin/Config)

### WFM-009 — Shrinkage rate

Paid time unavailable for handling contacts divided by paid time.

Formula: unavailable_paid_hours / paid_hours  
Unit / grain: ratio; period × site/team  
Evidence: proposed_operational_definition  
Sources: [GENESYS-WFM](https://docs.genesys.com/Documentation/WM/latest/Admin/SchedSumm)

### WFM-010 — Shrinkage-adjusted gross staffing

Net handling positions divided by productive share of paid time.

Formula: net_required_agents / (1 - shrinkage_rate)  
Unit / grain: agents; interval/shift × queue/team  
Evidence: proposed_operational_definition  
Sources: [GENESYS-WFM](https://docs.genesys.com/Documentation/WM/latest/Admin/SchedSumm)

### WFM-011 — Average speed of answer

Total queue delay for answered contacts divided by answered-contact count.

Formula: total_wait_seconds_for_answered / answered_contacts  
Unit / grain: seconds/contact; interval × queue/channel  
Evidence: source_defined  
Sources: [ICMI-ASA](https://www.icmi.com/files/StudentResourcePage/CCF/CCMetricsKPIs.pdf#page=20)

### WFM-012 — Abandon rate

Abandoned contacts divided by offered contacts.

Formula: abandoned_contacts / offered_contacts  
Unit / grain: ratio; interval × queue/channel  
Evidence: proposed_operational_definition  
Sources: [ICMI-SL](https://www.icmi.com/files/Certification/StudyGuides/Operations/Operations%20-%20Module%203%20-%20Study%20Guide.pdf#page=7)

### WFM-013 — Service level (answered-only variant)

Contacts answered within threshold divided by all answered contacts.

Formula: answered_within_threshold / answered_contacts  
Unit / grain: ratio; interval × queue/channel  
Evidence: source_variant  
Sources: [ICMI-SL](https://www.icmi.com/files/Certification/StudyGuides/Operations/Operations%20-%20Module%203%20-%20Study%20Guide.pdf#page=7)

### WFM-014 — Service level (answered + short-abandon variant)

Answered within threshold plus abandons within threshold, divided by all offered answered/abandoned traffic.

Formula: (answered_within_threshold + abandoned_within_threshold) / (answered_contacts + abandoned_contacts)  
Unit / grain: ratio; interval × queue/channel  
Evidence: source_defined  
Sources: [ICMI-SL](https://www.icmi.com/files/Certification/StudyGuides/Operations/Operations%20-%20Module%203%20-%20Study%20Guide.pdf#page=7)

### WFM-015 — First contact resolution

Issues resolved on first contact divided by eligible resolved issues.

Formula: first_contact_resolved_issues / eligible_resolved_issues  
Unit / grain: ratio; issue cohort × resolution window  
Evidence: proposed_operational_definition  
Sources: [ICMI-SL](https://www.icmi.com/files/Certification/StudyGuides/Operations/Operations%20-%20Module%203%20-%20Study%20Guide.pdf#page=7)

### WFM-016 — Schedule adherence (Genesys threshold variant)

Share of time an agent is deemed adherent after configured state and tolerance rules.

Formula: 1 - ((noncompliant_time + unmatched_time) / (scheduled_time + unmatched_time))  
Unit / grain: ratio; agent × day/shift  
Evidence: source_defined  
Sources: [GENESYS-ADH](https://fra.docs.genesys.com/extensions/Repository/cache/public/Workforce%20Management/8.0/80wm_ad.pdf#page=289)

### WFM-017 — Erlang C probability of waiting

Probability an arriving contact must wait in an M/M/n queue with no abandonment.

Formula: C(n,A) = ((A^n/n!) * (n/(n-A))) / (Σ[k=0..n-1](A^k/k!) + (A^n/n!)*(n/(n-A)))  
Unit / grain: ratio; interval × queue/channel  
Evidence: source_defined_model  
Sources: [ERLANG-C-PAPER](https://advances.vsb.cz/data/articles/2011/Vol%209%2C%20No%201/Electrical%20and%20Electronic%20Engineering/Erlang%20C%20Formula%20and%20its%20Use%20in%20the%20Call%20Centers.pdf#page=1), [GENESYS-WFM](https://docs.genesys.com/Documentation/WM/latest/Admin/SchedSumm)

### WFM-018 — Erlang C agents required for service target

Smallest integer staffing level whose Erlang C predicted service level meets the target for an interval.

Formula: min integer n>A such that 1 - C(n,A)*exp(-(n-A)*threshold_seconds/AHT_seconds) >= target_service_level  
Unit / grain: agents/interval; interval × queue/channel  
Evidence: source_defined_model  
Sources: [ERLANG-C-PAPER](https://advances.vsb.cz/data/articles/2011/Vol%209%2C%20No%201/Electrical%20and%20Electronic%20Engineering/Erlang%20C%20Formula%20and%20its%20Use%20in%20the%20Call%20Centers.pdf#page=1), [GENESYS-WFM](https://docs.genesys.com/Documentation/WM/latest/Admin/SchedSumm)

## Customer Experience

### CX-001 — Customer satisfaction top-box / top-two-box

Share of valid survey responses in specified highest response categories.

Formula: responses_in_selected_top_categories / valid_responses  
Unit / grain: ratio; survey question × customer cohort × period  
Evidence: proposed_operational_definition  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11)

### CX-002 — Net Promoter Score

Percentage of promoters minus percentage of detractors on the 0–10 recommendation item.

Formula: 100 * (promoters / valid_responses - detractors / valid_responses)  
Unit / grain: points (-100 to 100); survey cohort × period  
Evidence: source_defined  
Sources: [BAIN-NPS](https://media.bain.com/Images/LOYALTY_INSIGHTS_1_Introducing_the_Net_Promoter_system_update.pdf#page=7)

### CX-003 — Customer effort score (mean response) 

Mean response to a customer effort question after a defined interaction.

Formula: sum_effort_responses / valid_responses  
Unit / grain: scale points; interaction cohort × survey period  
Evidence: proposed_operational_definition  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11)

### CX-004 — Digital task completion rate

Share of eligible users who complete a specified task successfully.

Formula: successful_task_sessions / eligible_task_sessions  
Unit / grain: ratio; task × user/session cohort  
Evidence: source_defined_concept_operational_formula  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11), [ISO-UX](https://preview.sist.si/sist-preview/63500/33c267a5a7564f298f02bbd65721a181/ISO-9241-11-2018.pdf#page=12)

### CX-005 — Task time on task

Elapsed time from a defined task start to completion among successful attempts.

Formula: sum_successful_task_elapsed_seconds / successful_task_sessions  
Unit / grain: seconds/task; task × successful session cohort  
Evidence: source_defined_concept_operational_formula  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11), [ISO-UX](https://preview.sist.si/sist-preview/63500/33c267a5a7564f298f02bbd65721a181/ISO-9241-11-2018.pdf#page=12)

### CX-006 — Task error rate

Observed task errors per eligible task attempt.

Formula: observed_task_errors / eligible_task_sessions  
Unit / grain: errors/session; task × session cohort  
Evidence: source_defined_concept_operational_formula  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11)

### CX-007 — Telecom call setup success rate

Share of eligible call attempts successfully established within the specified measurement definition.

Formula: successful_call_setups / eligible_call_attempts  
Unit / grain: ratio; network cell/service × period  
Evidence: source_defined  
Sources: [ITU-E807](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-E.807-201402-I%21%21PDF-E&lang=e&type=items#page=7)

### CX-008 — Telecom dropped-call rate

Share of established calls released abnormally under the specified network KPI definition.

Formula: abnormally_released_established_calls / established_calls  
Unit / grain: ratio; network cell/service × period  
Evidence: source_defined  
Sources: [ITU-E807](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-E.807-201402-I%21%21PDF-E&lang=e&type=items#page=7)

### CX-009 — Digital financial transaction success rate

Share of eligible transaction attempts completing the defined transaction phase successfully.

Formula: successful_transactions / eligible_transaction_attempts  
Unit / grain: ratio; transaction type × phase × provider × period  
Evidence: source_defined_methodology  
Sources: [ITU-DFS](https://www.itu.int/en/publications/Documents/tsb/2020-FIGI-Methodology-for-measurement-report/files/basic-html/page35.html)

### CX-010 — Insurance loss ratio

Incurred losses relative to earned premiums under an insurance reporting basis.

Formula: incurred_losses / earned_premiums  
Unit / grain: ratio; line of business × underwriting/accounting period  
Evidence: source_defined  
Sources: [NAIC-LOSS](https://content.naic.org/glossary-insurance-terms?id=37)

### CX-011 — Insurance combined ratio

Loss ratio plus expense ratio; below 100% indicates underwriting profit under the specified basis.

Formula: loss_ratio + expense_ratio  
Unit / grain: ratio; insurer × line of business × period  
Evidence: source_defined  
Sources: [NAIC-COMBINED](https://content.naic.org/sites/default/files/inline-files/Global-Insurance-Market-Report-2025.pdf#page=20)

### CX-012 — Fintech complaint resolution within target

Share of eligible complaints resolved within a defined service target.

Formula: complaints_resolved_within_target / eligible_resolved_complaints  
Unit / grain: ratio; complaint cohort × product × period  
Evidence: proposed_policy_dependent  
Sources: [WB-COMPLAINTS](https://digitalfinance.worldbank.org/topics/financial-consumer-protection/complaints-handling-and-dispute-resolution)

## Finance Accounting

### FIN-001 — Net sales

Sales after returns, allowances, and discounts.

Formula: gross_sales - returns_allowances - discounts  
Unit / grain: currency; period × entity  
Evidence: source_aligned  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-002 — Cost of goods sold

Cost of inventory sold or used during a period under periodic accounting.

Formula: beginning_inventory + purchases_or_production - ending_inventory  
Unit / grain: currency; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-COGS](https://openstax.org/books/principles-financial-accounting/pages/10-2-calculate-the-cost-of-goods-sold-and-ending-inventory-using-the-periodic-method)

### FIN-003 — Gross profit

Net sales less cost of goods sold.

Formula: net_sales - cost_of_goods_sold  
Unit / grain: currency; period × entity  
Evidence: source_aligned  
Sources: [OPENSTAX-COGS](https://openstax.org/books/principles-financial-accounting/pages/10-2-calculate-the-cost-of-goods-sold-and-ending-inventory-using-the-periodic-method)

### FIN-004 — Gross margin

Gross profit as a share of net sales.

Formula: gross_profit / net_sales  
Unit / grain: ratio (×100 for percent display); period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-005 — Operating margin

Operating income as a share of net sales.

Formula: operating_income / net_sales  
Unit / grain: ratio (×100 for percent display); period × entity  
Evidence: source_aligned  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-006 — Net profit margin

Net income divided by net sales.

Formula: net_income / net_sales  
Unit / grain: ratio (×100 for percent display); period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-007 — Working capital

Current assets less current liabilities at a reporting date.

Formula: current_assets - current_liabilities  
Unit / grain: currency; as-of date × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-008 — Current ratio

Current assets relative to current liabilities.

Formula: current_assets / current_liabilities  
Unit / grain: ratio; as-of date × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-009 — Quick ratio

Current assets excluding inventory and prepayments relative to current liabilities.

Formula: (current_assets - inventory - prepayments) / current_liabilities  
Unit / grain: ratio; as-of date × entity  
Evidence: source_variant  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-010 — Cash ratio

Cash and cash equivalents divided by current liabilities.

Formula: cash_and_equivalents / current_liabilities  
Unit / grain: ratio; as-of date × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-011 — Inventory turnover

Cost of goods sold relative to average inventory.

Formula: cost_of_goods_sold / average_inventory  
Unit / grain: turns per period; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-012 — Days inventory outstanding

Approximate days inventory is held at the period’s COGS rate.

Formula: average_inventory / cost_of_goods_sold * period_days  
Unit / grain: days; period × entity  
Evidence: source_aligned  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### FIN-013 — Accounts receivable turnover

Net credit sales relative to average receivables.

Formula: net_credit_sales / average_accounts_receivable  
Unit / grain: turns per period; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-014 — Days sales outstanding

Approximate days to collect credit sales.

Formula: average_accounts_receivable / net_credit_sales * period_days  
Unit / grain: days; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### FIN-015 — Cash conversion cycle

Inventory days plus receivable days less supplier payable days.

Formula: days_inventory_outstanding + days_sales_outstanding - accounts_payable_days  
Unit / grain: days; period × entity  
Evidence: source_aligned  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### FIN-016 — Return on average assets

Net income relative to average total assets.

Formula: net_income / average_total_assets  
Unit / grain: ratio; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-PROFIT](https://openstax.org/books/principles-finance-2e/pages/6-6-profitability-ratios-and-the-dupont-method)

### FIN-017 — Return on average equity

Net income relative to average equity.

Formula: net_income / average_equity  
Unit / grain: ratio; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-PROFIT](https://openstax.org/books/principles-finance-2e/pages/6-6-profitability-ratios-and-the-dupont-method)

### FIN-018 — Total asset turnover

Net sales generated per unit of average total assets.

Formula: net_sales / average_total_assets  
Unit / grain: turns per period; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-PROFIT](https://openstax.org/books/principles-finance-2e/pages/6-6-profitability-ratios-and-the-dupont-method)

### FIN-019 — Debt-to-equity ratio

Total liabilities relative to owners’ equity.

Formula: total_liabilities / owners_equity  
Unit / grain: ratio; as-of date × entity  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### FIN-020 — Contribution margin ratio

Contribution margin as a share of sales.

Formula: contribution_margin / sales_revenue  
Unit / grain: ratio; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-CVP](https://openstax.org/books/principles-managerial-accounting/pages/3-2-calculate-a-break-even-point-in-units-and-dollars)

### FIN-021 — Break-even units

Units required for operating income of zero under CVP assumptions.

Formula: fixed_costs / contribution_margin_per_unit  
Unit / grain: units; scenario × product  
Evidence: source_defined  
Sources: [OPENSTAX-CVP](https://openstax.org/books/principles-managerial-accounting/pages/3-2-calculate-a-break-even-point-in-units-and-dollars)

### FIN-022 — Break-even sales

Revenue needed for operating income of zero under CVP assumptions.

Formula: fixed_costs / contribution_margin_ratio  
Unit / grain: currency; scenario × entity  
Evidence: source_defined  
Sources: [OPENSTAX-CVP](https://openstax.org/books/principles-managerial-accounting/pages/3-2-calculate-a-break-even-point-in-units-and-dollars)

### FIN-023 — Sales growth rate

Relative change in comparable sales from prior period.

Formula: (current_period_sales - prior_period_sales) / prior_period_sales  
Unit / grain: ratio; period × entity  
Evidence: source_defined  
Sources: [OPENSTAX-MKT](https://openstax.org/books/principles-marketing/pages/2-4-marketing-plan-progress-using-metrics)

## Fintech Customer Journey

### CX-015 — Digital account onboarding completion rate

Share of eligible onboarding starts that reach the defined active-account completion event.

Formula: completed_onboardings / eligible_onboarding_starts  
Unit / grain: ratio; onboarding cohort × channel × period  
Evidence: proposed_operational_definition  
Sources: [ITU-DFS](https://www.itu.int/en/publications/Documents/tsb/2020-FIGI-Methodology-for-measurement-report/files/basic-html/page35.html)

### CX-016 — Payment authentication success rate

Share of eligible payment authentication attempts successfully authenticated.

Formula: successful_authentications / eligible_authentication_attempts  
Unit / grain: ratio; payment method × channel × period  
Evidence: source_aligned_methodology  
Sources: [ITU-DFS](https://www.itu.int/en/publications/Documents/tsb/2020-FIGI-Methodology-for-measurement-report/files/basic-html/page35.html)

## Food Beverage Customer Journey

### FB-001 — Food-service order accuracy

Share of audited orders delivered with all requested items and modifications correct.

Formula: accurate_orders / audited_orders  
Unit / grain: ratio; location × channel × meal period  
Evidence: proposed_operational_definition  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11)

### FB-002 — Food-service order-to-ready time

Elapsed time from accepted order to order-ready event, measured per completed order.

Formula: mean(order_ready_timestamp - order_accepted_timestamp)  
Unit / grain: minutes/order; location × channel × daypart  
Evidence: proposed_operational_definition  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11)

### FB-003 — Food-service waste rate

Measured edible food waste divided by food prepared or purchased under a consistent boundary.

Formula: edible_food_waste_quantity / food_quantity_prepared  
Unit / grain: ratio; site × food category × period  
Evidence: proposed_scope_specific  
Sources: [FAO-LOSS](https://www.fao.org/platform-food-loss-waste/food-loss/food-loss-measurement/en)

## Human Resources

### HR-001 — Average headcount

Mean of beginning and ending employee headcount.

Formula: (beginning_headcount + ending_headcount) / 2  
Unit / grain: employees; period × organization/team  
Evidence: proposed_operational_definition  
Sources: [SHRM-TURN](https://www.shrm.org/topics-tools/news/employee-relations/attrition-definition-types-causes-mitigation-tips)

### HR-002 — Turnover rate

Departures divided by average workforce size.

Formula: departures / average_headcount  
Unit / grain: ratio; period × organization/team  
Evidence: source_defined  
Sources: [SHRM-TURN](https://www.shrm.org/topics-tools/news/employee-relations/attrition-definition-types-causes-mitigation-tips)

### HR-003 — Voluntary turnover rate

Voluntary departures divided by average workforce.

Formula: voluntary_departures / average_headcount  
Unit / grain: ratio; period × organization/team  
Evidence: source_aligned  
Sources: [SHRM-TURN](https://www.shrm.org/topics-tools/news/employee-relations/attrition-definition-types-causes-mitigation-tips)

### HR-004 — Opening-cohort retention rate

Members of opening workforce cohort still employed at period end, divided by opening cohort size.

Formula: opening_cohort_retained / opening_cohort_size  
Unit / grain: ratio; opening employee cohort × period  
Evidence: proposed_operational_definition  
Sources: [SHRM-TURN](https://www.shrm.org/topics-tools/news/employee-relations/attrition-definition-types-causes-mitigation-tips)

### HR-005 — Time to fill

Calendar days from requisition opening to candidate offer acceptance, averaged across filled requisitions.

Formula: sum_calendar_days_open_to_accept / accepted_fills  
Unit / grain: days; filled requisition cohort  
Evidence: source_defined  
Sources: [SHRM-TTF](https://www.shrm.org/content/dam/en/shrm/research/2025-recruiting-benchmarking-report.pdf#page=3)

### HR-006 — Cost per hire

Recruitment expenses divided by hires.

Formula: recruitment_costs / hires  
Unit / grain: currency/hire; hire period × organization/team  
Evidence: source_defined  
Sources: [SHRM-COST](https://www.shrm.org/content/dam/en/shrm/executive-network/insights/Talent-Access-Report-TOTAL.pdf#page=21)

### HR-007 — Offer acceptance rate

Accepted offers divided by offers extended.

Formula: accepted_offers / offers_extended  
Unit / grain: ratio; offer cohort × period  
Evidence: proposed_operational_definition  
Sources: [SHRM-COST](https://www.shrm.org/content/dam/en/shrm/executive-network/insights/Talent-Access-Report-TOTAL.pdf#page=21)

### HR-008 — Selection rate

Hires from an applicant cohort divided by applicants in that cohort.

Formula: hires_from_cohort / applicants_in_cohort  
Unit / grain: ratio; applicant cohort × selection window  
Evidence: source_aligned  
Sources: [SHRM-COST](https://www.shrm.org/content/dam/en/shrm/executive-network/insights/Talent-Access-Report-TOTAL.pdf#page=21)

### HR-009 — Unscheduled absence rate

Unscheduled absence hours as a share of scheduled work hours.

Formula: unscheduled_absence_hours / scheduled_work_hours  
Unit / grain: ratio; period × organization/team  
Evidence: proposed_operational_definition  
Sources: [SHRM-TURN](https://www.shrm.org/topics-tools/news/employee-relations/attrition-definition-types-causes-mitigation-tips)

### HR-010 — Labor productivity

Comparable output per labor hour.

Formula: real_output / hours_worked  
Unit / grain: output units/hour; period × activity/team  
Evidence: source_aligned  
Sources: [BLS-PROD](https://www.bls.gov/opub/hom/msp/calculation.htm)

### HR-011 — Revenue per employee

Revenue per average employee during period.

Formula: revenue / average_headcount  
Unit / grain: currency/employee; period × organization  
Evidence: proposed_operational_definition  
Sources: [BLS-PROD](https://www.bls.gov/opub/hom/msp/calculation.htm)

### HR-012 — Overtime share of paid hours

Overtime hours as a share of total paid hours.

Formula: overtime_hours / paid_hours  
Unit / grain: ratio; period × organization/team  
Evidence: proposed_operational_definition  
Sources: [BLS-PROD](https://www.bls.gov/opub/hom/msp/calculation.htm)

## Insurance Customer Journey

### CX-017 — Claim cycle time

Elapsed time between a defined claim event and a defined disposition or payment event.

Formula: mean(claim_disposition_timestamp - claim_notice_timestamp)  
Unit / grain: days/claim; claim cohort × line of business × period  
Evidence: proposed_operational_definition  
Sources: [WB-COMPLAINTS](https://digitalfinance.worldbank.org/topics/financial-consumer-protection/complaints-handling-and-dispute-resolution)

### CX-018 — First notice of loss digital completion rate

Share of eligible digital claim-start journeys that submit a valid first notice of loss.

Formula: valid_first_notices_submitted / eligible_digital_claim_starts  
Unit / grain: ratio; claim journey × product × channel × period  
Evidence: proposed_operational_definition  
Sources: [NIST-UX](https://www.nist.gov/system/files/documents/itl/hit/Guide_Final_Publication_Version.pdf#page=11)

## Operations Manufacturing

### MFG-001 — Overall equipment effectiveness

Product of availability, performance and quality ratios.

Formula: availability * performance * quality_rate  
Unit / grain: ratio; asset × shift/period  
Evidence: source_defined  
Sources: [LEAN-OEE](https://www.lean.org/lexicon-terms/overall-equipment-effectiveness/)

### MFG-002 — First pass yield

Units passing a process without rework or repair divided by units entering it.

Formula: units_passing_first_time / units_entering_process  
Unit / grain: ratio; process step × production cohort  
Evidence: source_defined  
Sources: [ASQ-FPY](https://asq.org/quality-resources/quality-glossary)

### MFG-003 — Takt time

Available production time divided by customer demand for the same period.

Formula: available_production_time / customer_demand_units  
Unit / grain: time/unit; line × demand period  
Evidence: source_defined  
Sources: [LEAN-TAKT](https://www.lean.org/lexicon-terms/takt-time/)

### MFG-004 — Energy intensity

Energy consumed per unit of physical output.

Formula: energy_consumed / physical_output  
Unit / grain: energy/unit; facility/process × period  
Evidence: source_defined  
Sources: [ENERGY-DOE](https://www1.eere.energy.gov/manufacturing/eguide/iso_step_2_7.html)

### MFG-005 — Cost of quality

Prevention, appraisal, internal failure and external failure costs under the selected quality-cost model.

Formula: prevention_cost + appraisal_cost + internal_failure_cost + external_failure_cost  
Unit / grain: currency; organization/process × period  
Evidence: source_defined_framework  
Sources: [ASQ-COQ](https://asq.org/quality-resources/cost-of-quality/)

## Project Management

### PM-001 — Schedule variance

Earned value minus planned value at a project status date.

Formula: earned_value - planned_value  
Unit / grain: currency; project × status date  
Evidence: source_defined  
Sources: [PMI-EVM](https://www.pmi.org/learning/library/evm-cpm-evaluate-project-performance-6355)

### PM-002 — Cost performance index

Earned value divided by actual cost.

Formula: earned_value / actual_cost  
Unit / grain: ratio; project × status date  
Evidence: source_defined  
Sources: [PMI-EVM](https://www.pmi.org/learning/library/evm-cpm-evaluate-project-performance-6355)

### PM-003 — Schedule performance index

Earned value divided by planned value.

Formula: earned_value / planned_value  
Unit / grain: ratio; project × status date  
Evidence: source_defined  
Sources: [PMI-EVM](https://www.pmi.org/learning/library/evm-cpm-evaluate-project-performance-6355)

## Retail

### RTL-001 — Retail conversion rate

Share of eligible store visits that result in a purchase.

Formula: transactions / eligible_store_visits  
Unit / grain: ratio; store × channel × daypart/period  
Evidence: proposed_operational_definition  
Sources: [OPENSTAX-RETAIL](https://openstax.org/books/principles-marketing/pages/18-3-retailing-strategy-decisions)

### RTL-002 — Average transaction value

Net sales divided by number of transactions under a stated returns/tax policy.

Formula: net_sales / transactions  
Unit / grain: currency/transaction; store/channel × period  
Evidence: proposed_operational_definition  
Sources: [OPENSTAX-RETAIL](https://openstax.org/books/principles-marketing/pages/18-3-retailing-strategy-decisions)

### RTL-003 — Retail gross margin percentage

Sales less cost of goods sold, divided by sales.

Formula: (net_sales - cost_of_goods_sold) / net_sales  
Unit / grain: ratio; SKU/category/store × period  
Evidence: source_aligned  
Sources: [OPENSTAX-RETAIL](https://openstax.org/books/principles-marketing/pages/18-3-retailing-strategy-decisions)

## Sales Marketing

### SAL-001 — Quota attainment

Closed-won amount as a share of assigned quota.

Formula: closed_won_amount / quota_amount  
Unit / grain: ratio; quota period × seller/team  
Evidence: source_defined  
Sources: [SALESFORCE-FORECAST](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_forecast_insights.htm&language=en_US&type=5)

### SAL-002 — Opportunity win rate (count)

Closed-won opportunities divided by all closed opportunities, won and lost.

Formula: closed_won_count / (closed_won_count + closed_lost_count)  
Unit / grain: ratio; close period × seller/team  
Evidence: source_defined  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5)

### SAL-003 — Dollar win rate

Closed-won amount divided by amount of closed-won plus closed-lost opportunities.

Formula: closed_won_amount / (closed_won_amount + closed_lost_amount)  
Unit / grain: ratio; close period × seller/team  
Evidence: source_aligned  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5)

### SAL-004 — Average won deal size

Mean amount of closed-won opportunities.

Formula: closed_won_amount / closed_won_count  
Unit / grain: currency/opportunity; close period × seller/team  
Evidence: source_defined  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5)

### SAL-005 — Average days to close

Mean calendar duration from opportunity creation to close among won deals.

Formula: sum_days_to_close_won / closed_won_count  
Unit / grain: days; close period × seller/team  
Evidence: source_defined  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5)

### SAL-006 — Pipeline coverage (gap basis)

Open pipeline relative to remaining quota after closed-won sales.

Formula: open_pipeline_amount / (quota_amount - closed_won_amount)  
Unit / grain: ratio; quota period × seller/team  
Evidence: source_defined  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5), [SALESFORCE-FORECAST](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_forecast_insights.htm&language=en_US&type=5)

### SAL-007 — Gap to quota

Quota remaining after closed-won sales.

Formula: quota_amount - closed_won_amount  
Unit / grain: currency; quota period × seller/team  
Evidence: source_defined  
Sources: [SALESFORCE-FORECAST](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_forecast_insights.htm&language=en_US&type=5)

### SAL-008 — Lead-to-opportunity conversion

Leads converted into opportunities relative to an eligible lead cohort.

Formula: leads_converted_to_opportunities / eligible_leads  
Unit / grain: ratio; lead cohort × conversion window  
Evidence: source_aligned  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5)

### SAL-009 — Customer acquisition cost

Sales and marketing acquisition expense per new customer acquired.

Formula: sales_marketing_acquisition_cost / new_customers  
Unit / grain: currency/customer; period × acquisition cohort  
Evidence: source_defined  
Sources: [OPENSTAX-MKT](https://openstax.org/books/principles-marketing/pages/2-4-marketing-plan-progress-using-metrics)

### SAL-010 — Simple customer lifetime value

Simple estimated customer value using annual profit and expected retained years less acquisition cost.

Formula: annual_profit_per_customer * average_years_retained - customer_acquisition_cost  
Unit / grain: currency/customer; customer segment × estimate date  
Evidence: source_defined  
Sources: [OPENSTAX-MKT](https://openstax.org/books/principles-marketing/pages/2-4-marketing-plan-progress-using-metrics)

### SAL-011 — Cost per click

Campaign spend divided by clicks.

Formula: campaign_spend / clicks  
Unit / grain: currency/click; campaign × period  
Evidence: source_defined  
Sources: [OPENSTAX-ADS](https://openstax.org/books/principles-marketing/pages/14-3-the-use-of-metrics-to-measure-advertising-campaign-effectiveness)

### SAL-012 — Click-through rate

Eligible ad clicks divided by eligible impressions.

Formula: clicks / impressions  
Unit / grain: ratio; campaign × period  
Evidence: source_aligned  
Sources: [OPENSTAX-ADS](https://openstax.org/books/principles-marketing/pages/14-3-the-use-of-metrics-to-measure-advertising-campaign-effectiveness)

### SAL-013 — Cost per acquisition

Campaign spend per attributed conversion.

Formula: campaign_spend / attributed_conversions  
Unit / grain: currency/conversion; campaign × attribution window  
Evidence: source_defined  
Sources: [OPENSTAX-ADS](https://openstax.org/books/principles-marketing/pages/14-3-the-use-of-metrics-to-measure-advertising-campaign-effectiveness)

### SAL-014 — Return on ad spend

Attributed revenue per advertising dollar.

Formula: attributed_revenue / advertising_spend  
Unit / grain: ratio; campaign × attribution window  
Evidence: source_aligned  
Sources: [OPENSTAX-ADS](https://openstax.org/books/principles-marketing/pages/14-3-the-use-of-metrics-to-measure-advertising-campaign-effectiveness)

### SAL-015 — Marketing ROI (contribution basis)

Attributed contribution after campaign spend, relative to campaign spend.

Formula: (attributed_contribution - campaign_spend) / campaign_spend  
Unit / grain: ratio; campaign × attribution window  
Evidence: proposed_operational_definition  
Sources: [OPENSTAX-ADS](https://openstax.org/books/principles-marketing/pages/14-3-the-use-of-metrics-to-measure-advertising-campaign-effectiveness)

### SAL-016 — Conversion rate

Conversions divided by eligible opportunities at the named funnel step.

Formula: conversions / eligible_visits  
Unit / grain: ratio; channel/campaign × period  
Evidence: source_aligned  
Sources: [OPENSTAX-ADS](https://openstax.org/books/principles-marketing/pages/14-3-the-use-of-metrics-to-measure-advertising-campaign-effectiveness)

### SAL-017 — Sales velocity

Heuristic pipeline value expected per day using opportunity count, average size, win rate, and sales-cycle duration.

Formula: qualified_opportunities * average_deal_size * win_rate / sales_cycle_days  
Unit / grain: currency/day; pipeline snapshot × team  
Evidence: proposed_operational_definition  
Sources: [SALESFORCE-TEAM](https://help.salesforce.com/s/articleView?id=sales.revenue_insights_team.htm&language=en_US&type=5)

### SAL-018 — Average order value

Net sales divided by completed orders.

Formula: net_sales / completed_orders  
Unit / grain: currency/order; period × channel/store  
Evidence: proposed_operational_definition  
Sources: [OPENSTAX-MKT](https://openstax.org/books/principles-marketing/pages/2-4-marketing-plan-progress-using-metrics)

## Subscription Services

### SUB-001 — Monthly recurring revenue

Monthly-normalized recurring subscription amounts for active subscriptions under a stated policy.

Formula: Σ(active_subscription_monthly_amounts)  
Unit / grain: currency/month; business × calendar month  
Evidence: source_defined_non_gaap  
Sources: [STRIPE-MRR](https://support.stripe.com/questions/understanding-monthly-recurring-revenue-%28mrr%29-and-annual-recurring-revenue-%28arr%29)

### SUB-002 — Monthly recurring revenue churn

Recurring revenue lost from cancellations or downgrades during month relative to opening recurring revenue.

Formula: churned_recurring_revenue / opening_MRR  
Unit / grain: ratio; customer cohort × month  
Evidence: proposed_operational_definition  
Sources: [STRIPE-MRR](https://support.stripe.com/questions/understanding-monthly-recurring-revenue-%28mrr%29-and-annual-recurring-revenue-%28arr%29)

### SUB-003 — Annual recurring revenue

Annualized recurring subscription revenue; common simplified convention multiplies monthly recurring revenue by 12.

Formula: MRR * 12  
Unit / grain: currency/year; business × month-end snapshot  
Evidence: source_defined_non_gaap  
Sources: [STRIPE-MRR](https://support.stripe.com/questions/understanding-monthly-recurring-revenue-%28mrr%29-and-annual-recurring-revenue-%28arr%29)

## Supply Chain

### SCM-001 — Perfect order fulfillment

Share of orders meeting all defined customer requirements for accuracy, completeness, timing, condition and documentation.

Formula: perfect_orders / eligible_orders  
Unit / grain: ratio; order cohort × delivery period  
Evidence: source_defined  
Sources: [ASCM-SCOR](https://scor.ascm.org/performance/reliability/RL.1.1)

### SCM-002 — Inventory turnover

Cost of goods sold divided by average inventory value over the same period.

Formula: cost_of_goods_sold / average_inventory_value  
Unit / grain: turns/period; SKU/category/business × period  
Evidence: source_defined  
Sources: [OPENSTAX-FIN](https://openstax.org/books/introduction-business-2e/pages/14-7-analyzing-financial-statements)

### SCM-003 — Days inventory outstanding

Average inventory expressed as days of cost of goods sold.

Formula: average_inventory_value / cost_of_goods_sold * days_in_period  
Unit / grain: days; business/category × period  
Evidence: source_aligned  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### SCM-004 — Days sales outstanding

Average receivables expressed as days of credit sales.

Formula: average_accounts_receivable / credit_sales * days_in_period  
Unit / grain: days; business × period  
Evidence: source_defined  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### SCM-005 — Days payable outstanding

Average trade payables expressed as days of relevant purchases or COGS.

Formula: average_accounts_payable / purchases * days_in_period  
Unit / grain: days; business × period  
Evidence: proposed_operational_definition  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### SCM-006 — Cash conversion cycle

Days inventory plus days receivable minus days payable.

Formula: DIO + DSO - DPO  
Unit / grain: days; business × period  
Evidence: source_defined  
Sources: [OPENSTAX-CCC](https://openstax.org/books/principles-finance-2e/pages/19-1-what-is-working-capital)

### SCM-007 — Order fill rate

Share of requested units fulfilled immediately from available stock, subject to the chosen fill-rate definition.

Formula: units_fulfilled_first_shipment / units_ordered  
Unit / grain: ratio; order line or SKU cohort × period  
Evidence: proposed_operational_definition  
Sources: [ASCM-SCOR](https://scor.ascm.org/performance/reliability/RL.1.1)

### SCM-008 — Food loss percentage

Measured loss quantity divided by the initial commodity quantity at a specified supply-chain stage.

Formula: loss_quantity / initial_quantity  
Unit / grain: ratio; commodity × stage × period  
Evidence: source_defined_scope_specific  
Sources: [FAO-FLP](https://assets.fsnforum.fao.org/public/Methodology_note_of_core_indicators_food_and_agriculture_22.03.20_CONSULTATION.pdf#page=48), [FAO-LOSS](https://www.fao.org/platform-food-loss-waste/food-loss/food-loss-measurement/en)

## Telecom Customer Journey

### CX-013 — Telecom call completion rate

Share of eligible call attempts that complete without being blocked or dropped, under the defined service KPI protocol.

Formula: successfully_completed_calls / eligible_call_attempts  
Unit / grain: ratio; service/network region × period  
Evidence: source_aligned  
Sources: [ITU-E807](https://www.itu.int/rec/dologin_pub.asp?id=T-REC-E.807-201402-I%21%21PDF-E&lang=e&type=items#page=7)

### CX-014 — Telecom customer care first-contact resolution

Share of eligible customer care issues resolved on first contact within a defined repeat-contact window.

Formula: issues_resolved_first_contact / eligible_resolved_issues  
Unit / grain: ratio; issue cohort × channel × period  
Evidence: proposed_operational_definition  
Sources: [ICMI-SL](https://www.icmi.com/files/Certification/StudyGuides/Operations/Operations%20-%20Module%203%20-%20Study%20Guide.pdf#page=7)
