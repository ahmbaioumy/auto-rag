Invented, reproducible contact-centre calls for core-layer development

Run make_data.py with the project's Python interpreter. The default output directory is
coredata-output under the current working directory. Pass --output-directory to choose a
different writable destination, --calls-per-month for a smaller fixture, or --large for the
configured large size. The generator writes one SQLite file and one SQL Server T-SQL script
for each year database. SQL Server INSERT batches obey the named insert_batch_size setting.

make_data.py owns the event generator. Its event list is the truth source for expected.py;
expected.py does not read generated tables. cases.py records the expected calculate, ask,
or refuse behavior and why. test_coredata.py checks deterministic output, delivery counts,
three independent SQL comparisons, trap presence, and escaped T-SQL text.

The monthly transaction tables retain a distinct delivery_id so duplicate and corrected
deliveries remain representable. Their repeated call_id is the event identity to reconcile.
July intentionally has no wait field, August has no survey_score column while other months
contain NULL survey values, and October wait values use minutes. The cumulative snapshot,
wide relation, linked lookup tables, unrelated staff table, source_month_coverage registry,
period-specific code_definitions, and sixty tiny month-keyed tables are separate discovery traps. The
second year's September coverage status is partial. Private caller-number values are synthetic
and must remain rights protected.

This data and its questions are invented development material. It contains no real company,
person, address, or telephone number.
