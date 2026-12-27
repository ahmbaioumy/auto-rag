# Contact-centre practice data

Everything in this folder is invented for practice. Names, phone numbers, email addresses, events, comments, and business results do not describe a real operator or person. Email addresses use the reserved `.invalid` suffix.

Run `python make.py` to recreate `contactcentre.sqlite`, two two-page PDF leaflets, and monthly queue targets. The script uses a repeatable seed. `settings.json` records the generation settings. Run `python check.py` to verify links and reconciliation.

## Tables and columns

- `queues(queue_id, name, channel)` names the service queues and their primary channel.
- `teams(team_id, name, queue_id)` assigns each team to a queue.
- `agents(agent_id, name, team_id, hired_on)` records fictional staff and team membership.
- `customers(customer_id, name, phone, email, town, segment, since)` stores invented customer profiles; some contact fields are empty.
- `contact_reasons(reason_id, name, category)` provides reason labels used by calls and contacts.
- `calls(call_id, occurred_at, queue_id, agent_id, customer_id, reason_id, outcome, offered, answered, abandoned, wait_seconds, talk_seconds, hold_seconds, after_call_seconds, transferred)` records phone queue events. Answered calls have an agent; abandoned calls may not.
- `contacts(contact_id, occurred_at, customer_id, channel, reason_id, resolved, repeat_of_contact_id)` records calls, chats, emails, and social contacts. A repeat can point to an earlier contact.
- `surveys(survey_id, contact_id, score, satisfaction, comment)` has one response per selected contact, with a 0–10 score and 1–5 satisfaction rating.
- `quality_criteria(criterion_id, name, max_score)` defines review dimensions and their maxima.
- `quality_reviews(review_id, reviewed_on, agent_id, reviewer, total_score, critical_error)` records review headers.
- `quality_review_scores(review_id, criterion_id, score)` stores criterion scores for each quality review.
- `product_categories(category_id, name)` groups products.
- `products(product_id, category_id, name, list_price, active)` lists fictional products.
- `sales(sale_id, sold_on, customer_id, agent_id, channel, status)` records sales and cancellations.
- `sale_items(item_id, sale_id, product_id, quantity, unit_price)` records products on each sale.
- `packages(package_id, name, monthly_price, data_gb, minutes, valid_from, valid_to)` describes plan terms over their availability period.
- `subscriptions(subscription_id, customer_id, package_id, start_date, end_date, status)` records customer plan history.
- `schedules(schedule_id, agent_id, work_day, planned_minutes, worked_minutes)` records planned and worked daily minutes.

## Links

Declared SQLite links connect teams to queues, agents to teams, calls to queues/agents/customers/reasons, contacts to customers/reasons and earlier contacts, surveys to contacts, review scores to reviews and criteria, products to categories, sales to customers/agents, sale items to sales/products, subscriptions to customers/packages, and schedules to agents. Two intentionally undeclared links are `quality_reviews.agent_id → agents.agent_id` and `sales.agent_id → agents.agent_id`; use the matching identifiers to join them. Quality criterion rows join to their review through `quality_review_scores`.

## Companion files

`starter_package.pdf` and `traveller_package.pdf` are fictional two-page text leaflets covering price, included service, cancellation, and roaming. `monthly_queue_targets.xlsx` contains one monthly target per queue and a monthly `TOTAL` row. If openpyxl is unavailable when generated, the same data is written to `monthly_queue_targets.csv`.

These files describe fields and relationships only; they do not include ready-made analysis formulas.
