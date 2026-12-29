"""The comparison of the tables of one column: what it finds and what it cannot find."""
from __future__ import annotations

import random

from autorag.engine import plausibility

LIMITS = {"least": 30, "distinct": 20, "far_ratio": 1.5, "better_margin": 1.25, "spread_limit": 3,
          "usual_factors": [60, 100, 1000, 3600]}


def _tables(factor_late: float = 1.0, scale_late: float = 1.0, months: int = 12, late: int = 8, marks: bool = False,
            drift: float = 0.0):
    """`scale_late`: how the source writes the late tables (minutes: 1/60); `factor_late`: what the map multiplies with."""
    rng = random.Random(7)
    parts = []
    for month in range(months):
        season = 1 + 0.3 * (month % 4) / 3 + drift * (month >= late)
        true = [rng.randrange(1, 6) if marks else rng.uniform(30, 600) * season for _ in range(200)]
        written = [v * (scale_late if month >= late else 1) * (factor_late if month >= late else 1) for v in true]
        parts.append(plausibility.Part(f"t{month:02d}", f"2025-{month + 1:02d}", written, 0,
                                       factor_late if month >= late else 1.0))
    return parts


def _run(parts):
    return plausibility.compare(parts, **LIMITS)


def test_the_right_factor_and_the_seasons_are_near():
    assert _run(_tables(60, 1 / 60)).result == "near"
    assert _run(_tables()).result == "near"


def test_hundred_instead_of_sixty_is_far_and_sixty_is_named():
    found = _run(_tables(100, 1 / 60))
    assert (found.result, found.better_factor, found.applied_factor) == ("far", 60, 100), found
    assert found.tables == ("t08", "t09", "t10", "t11")


def test_a_forgotten_conversion_and_a_forgotten_currency_rate_are_far():
    assert _run(_tables(1, 1 / 60)).better_factor == 60
    assert _run(_tables(1, 1 / 3.6725)).result == "far"
    assert _run(_tables(1, 1 / 1.95583)).result == "far"


def test_what_cannot_be_seen():
    assert _run(_tables(1, 1 / 1.17)).result == "near"  # a rate close to one looks like a normal year
    assert _run(_tables(1, 1 / 60, late=0)).result == "near"  # every table wrong alike
    assert _run(_tables(marks=True)).result == "not_comparable"  # marks and small counts
    assert _run(_tables(drift=1.5)).result == "far"  # a true change of the business looks the same: the admin is asked
