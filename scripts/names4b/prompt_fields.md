For this request the one entry is a database table. You get its name and its column names, types and roles, and sometimes its linked tables. You get no rows.
Fill the JSON object:
table_is: what the table is, in one sentence.
one_row_is: what one row of the table is.
table_names: up to 8 everyday names a person may use for this table or its rows.
verbs: up to 8 verbs a person may use to ask for the figures of this table.
columns: every column of this table exactly once, with its meaning and, for an important column, up to 4 everyday names (else an empty list).
Describe only the table named in "table"; linked tables are context.
