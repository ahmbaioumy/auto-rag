# The repair business of the bench (invented): what every table and column means

Written before the walk, from the tables and column names of autorag/tests/test_confirm_way.py::_make. It is not given
to the app: the app sees the names and the values only. The reference (reference.json) is written from this page.

| table | one line is | own number of a line |
|---|---|---|
| workshops | one repair workshop | workshop_id |
| jobs | one repair job done at one workshop | job_id |
| fittings | one kind of part fitted on one job (piece_no numbers the lines of the job) | none of its own |

- workshops: workshop_id number of the workshop; workshop_name its name; town where it is.
- jobs: job_id number of the job; workshop_id the workshop; state where the job stands; opened the day it was opened;
  hours working hours on the job.
- fittings: job_id the job; piece_no the line on the job (a number of the line, never added up); pieces how many pieces.
