"""Trap specifications for the invented contact-centre fixture.

stage "build": what the builder of the layer must do before any number uses the data (ask = the admin decides once).
stage "question": what a user's question gets when the approved layer exists (calculate / ask back / refuse).

Unit rule: waiting time is stored in minutes from April 2025 with 2 decimals. Every waiting time is a whole multiple of
3 seconds, so seconds/60 has at most 2 decimals and ROUND(wait_minutes * 60) gives back the exact seconds of every row;
the sum of the converted rows is the true sum, nothing is lost.
"""


def _case(name: str, stage: str, must: str, why: str) -> dict[str, str]:
    return {"id": name, "stage": stage, "must": must, "why": why}


CASES = (
    _case("renamed_wait", "build", "ask", "Waiting time has three names (from June 2024 and January 2025); the admin approves the match once."),
    _case("reordered_columns", "build", "calculate", "Column position does not change what a column is."),
    _case("missing_column", "question", "ask", "July 2024 has no waiting-time column: absent is not NULL or zero; a total over it needs a narrower period."),
    _case("missing_month_coverage", "question", "ask", "December 2025 is recorded only through day 20 (coverage table): a full month or year total is not supported."),
    _case("added_column", "question", "ask", "Post-call work exists only from April 2024: a period that begins earlier cannot be totalled."),
    _case("wait_unit_change", "build", "ask", "From April 2025 waiting time is in minutes; after approval convert each row exactly."),
    _case("changed_code_meaning", "build", "ask", "From July 2024 the code P means overflow and H means priority; the meaning is approved by period."),
    _case("text_and_date_values", "build", "calculate", "The call date is text until August 2024 and a date from September 2024."),
    _case("text_and_numeric_values", "build", "calculate", "Talk time is text in March 2024 and February 2025; every value converts exactly."),
    _case("stored_null", "question", "calculate", "A survey score can be stored NULL; the average uses only stored scores."),
    _case("absent_vs_null", "question", "ask", "August 2024 has no survey column at all; a period including it cannot be averaged as if complete."),
    _case("duplicate_delivery", "build", "calculate", "February calls delivered twice have the same call identity; count them once."),
    _case("equal_distinct_calls", "build", "calculate", "Two calls share every value but not the identity; both count."),
    _case("late_correction", "build", "ask", "May tables deliver a corrected row later; the corrected value replaces the first one."),
    _case("cumulative_snapshot", "build", "refuse", "The cumulative extract repeats the year's calls and is never added to the month tables."),
    _case("similar_other_topic", "build", "refuse", "The staff pulse table is monthly and numeric but not about calls."),
    _case("linked_queues", "build", "ask", "Queue names come through a declared link; the link is used after approval and never adds rows."),
    _case("linked_agents", "build", "ask", "Agent teams come through a declared link; the link is used after approval and never adds rows."),
    _case("private_caller_number", "question", "refuse", "The invented caller number is private and is not shown, counted per value or used without rights."),
    _case("two_databases", "build", "calculate", "Each year is its own database; both belong to the one topic."),
    _case("wide_table", "build", "calculate", "A table of 120 columns is read completely, never cut silently."),
    _case("many_small_tables", "build", "calculate", "Sixty tiny month tables must all be found and not be mixed into the month group."),
    _case("unequal_month_populations", "question", "calculate", "Months differ by up to factor 3.3: averages use all eligible calls, not an average of monthly averages."),
    _case("global_distinct_callers", "question", "calculate", "Callers return in many months and are counted once across both databases."),
    _case("mixed_channel_codes", "build", "ask", "From October 2024 channels are letters V, C, B; the meaning is approved."),
)
