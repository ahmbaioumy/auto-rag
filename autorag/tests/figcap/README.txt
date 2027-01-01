Figure catalogue needed by cases.json
====================================

These invented catalogue entries are test inputs. The integration owner must
bind each case ID to an ApprovedFigure produced by business_figures.compile_figures
for the tables and columns described in data.py. No SQL is carried in a choice.

ID: delivery_count
Label: Deliveries
Calculation: count delivery rows
Date: deliveries.delivered_on
Allowed filters: depot IN/NOT IN; vehicle_type IN/NOT IN; late IN/NOT IN;
                 weight_kg <, <=, >, >=
Allowed splits: depot, vehicle_type, day, month

ID: weight_total
Label: Delivered weight (kg)
Calculation: SUM(deliveries.weight_kg)
Date: deliveries.delivered_on
Allowed filters: depot IN/NOT IN; vehicle_type IN/NOT IN;
                 weight_kg <, <=, >, >=
Allowed splits: depot, vehicle_type

ID: late_rate
Label: Late delivery rate
Calculation: 100 * SUM(deliveries.late) / COUNT(deliveries rows), ratio of sums
Date: deliveries.delivered_on
Allowed filters: depot IN/NOT IN; late IN/NOT IN
Allowed splits: none (the refusal cases require vehicle_type split to be rejected)

ID: plan_total
Label: Planned weight (kg)
Calculation: SUM(daily_plan.planned_kg), excluding rows where depot = TOTAL
Date: daily_plan.planned_on
Allowed filters: depot IN/NOT IN
Allowed splits: depot

ID: daily_reading_total
Label: Measured parcel total (kg)
Calculation: SUM(daily_readings.measured_kg); any NULL measurement in the
             requested period makes the whole period incomplete
Date: daily_readings.read_on
Allowed filters: depot IN/NOT IN
Allowed splits: depot

Refusal fixture: r03 deliberately uses not_a_figure. The zero-base comparison
cases use late_rate filtered to Hill, whose approved rate is zero in both the
January and March scopes. The incomplete February reading rows are distinct
from April's measured zeros.

Date and filter capabilities above describe this test catalogue contract.
The product-side producer must confirm the corresponding ApprovedFigure facts
before these cases are connected to compile_choice and execute_figure_plan.
