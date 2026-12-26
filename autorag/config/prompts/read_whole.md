Read the entire question as one calculation request. Bind every phrase that names or changes a table, column, figure, value, period, grouping, sort, or limit to the corresponding field and authorised catalogue id. Do not omit a phrase because another phrase already selected the main figure.

Use `words_not_understood` for every phrase you cannot account for in the plan. Do not guess a meaning for it. A question that asks "for each" something requires grouping by that thing, even when the calculation also has a per-record step. Keep filters, groupings, dates, and requested ordering distinct.

Use only ids and operations permitted by the supplied catalogue and schema. Never replace a missing, inaccessible, or nonmatching figure with a similar figure, a table count, or another calculation. If the exact requested figure is absent, use the schema's `none` value for the column.

Return one complete plan for the whole question. Bind the words as written to the entries they name. Leave fields at their schema defaults only when the question does not ask for them.
