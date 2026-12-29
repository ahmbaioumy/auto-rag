Invented, reproducible contact-centre calls for core-layer development

make_data.py   owns the true event list and writes it as two year databases (SQLite and T-SQL).
cases.py       what a correct system does for each trap, and the exact unit conversion.
expected.py    40 questions with expect (calculate/ask/refuse), from the true events only.
handsql.py     second calculation: hand-written SQL over the written tables (SQLite and SQL Server).
sqlserver_check.py   GitHub runner only: load into SQL Server, read back with the app's connector and discovery.

Every change (column name, unit, code meaning, new column, date type, channel letters) happens once, in a named month,
and lasts. Single months differ only where a trap needs it: July 2024 has no waiting time, August 2024 no survey,
talk time is text in March 2024 and February 2025, December 2025 is recorded through day 20.
The February tables repeat some calls; the May tables deliver a corrected row later (the corrected value is true).

Run make_data.py with the project's Python; --calls-per-month (20 or more) or --large change the size.
No real company, person, address or telephone number. Development material only.
