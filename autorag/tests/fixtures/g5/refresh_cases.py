"""Synthetic held-out scenario identifiers and independent expected outcomes."""

REFRESH_CASES = (
    ("changed-answer", "Queue Cedar", "Queue Maple"),
    ("delete-disappears", "syn-cedar", None),
    ("grant-revoke", "allowed", "denied"),
    ("two-source-preservation", ("source-a-v2", "source-b-v1")),
)
FRESHNESS_CASES = (("boundary", 4.0, "allow-historical"), ("over-boundary", 4.01, "refuse"),
                   ("unknown-age", None, "refuse"), ("latest-snapshot", 0.0, "refuse"))
assert REFRESH_CASES and FRESHNESS_CASES
