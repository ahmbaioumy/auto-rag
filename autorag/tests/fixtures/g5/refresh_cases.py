"""Synthetic held-out scenario datasets and independent expected outcomes for G5."""

from __future__ import annotations

REFRESH_CASES = (
    ("changed-answer", "Queue Cedar", "Queue Maple"),
    ("delete-disappears", "syn-cedar", None),
    ("grant-revoke", "allowed", "denied"),
    ("two-source-preservation", ("source-a-v2", "source-b-v1")),
)

FRESHNESS_CASES = (
    ("boundary", 4.0, "historical"),
    ("over-boundary", 4.01, "refuse"),
    ("unknown-age", None, "refuse"),
    ("latest-snapshot", 0.0, "refuse"),
)

SYNTHETIC_SOURCE_RECORDS = {
    "src_queues_v1": (
        {"id": "syn-cedar", "source_id": "src_queues", "text": "Queue Cedar", "watermark": "wm-1"},
    ),
    "src_queues_v2": (
        {"id": "syn-maple", "source_id": "src_queues", "text": "Queue Maple", "watermark": "wm-2"},
    ),
    "src_policy_v1": (
        {"id": "syn-policy-1", "source_id": "src_policy", "text": "Policy Alpha", "watermark": "wm-p1"},
    ),
}

SYNTHETIC_PRINCIPALS = {
    "alice": ("role_analyst",),
    "bob": ("role_guest",),
}

UNICODE_HIDDEN_NAMES = (
    "Zażółć Gęślą Jaźń",
    "Алексей_Скрытый",
)

NON_ENGLISH_QUESTIONS = (
    "¿Cuál es la cola sintética?",
    "Какая синтетическая очередь?",
)

VALID_SOURCE_REFRESH_OVERRIDES = (
    {
        "source_id": "src_queues",
        "schedule": "03:30",
        "max_age_hours": 12,
        "retries": 2,
        "retry_delay_min": 10,
        "stale_behavior": "fail_closed",
    },
)

INVALID_SOURCE_REFRESH_OVERRIDES = (
    {"source_id": "", "schedule": "daily_time"},
    {"source_id": "src_queues", "max_age_hours": 0},
    {"source_id": "src_queues", "stale_behavior": "serve_stale"},
    {"source_id": "src_queues", "unknown_extra_key": True},
)

assert REFRESH_CASES and FRESHNESS_CASES and SYNTHETIC_SOURCE_RECORDS
