# The repair business (invented): what every table and column means

| table | one line is |
|---|---|
| workshops | one repair workshop: workshop_id, workshop_name, town |
| jobs | one repair job: job_id, workshop_id (the workshop that does it), state (Finished, Waiting or Cancelled), opened (the date the job counts for), hours (hours worked on the job) |
| fittings | one line of pieces fitted on a job: job_id, piece_no (number of the line), pieces (how many pieces) |

## Figures the business uses
number of jobs; hours worked on jobs (sum of hours); average, longest and shortest hours of a job; percent of jobs in a
state; number of workshops; number of different workshops that had jobs; pieces fitted (sum of pieces); number of
fitting lines; number of different jobs with a fitting; average pieces per job with a fitting.
