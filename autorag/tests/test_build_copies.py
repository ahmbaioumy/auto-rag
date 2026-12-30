"""The same list twice (invented data): noticed and asked about before anything is added up."""
from __future__ import annotations

import random

import pytest

from autorag.tests.test_build_periods import _d, independent, run, total

SPAN = ("2025-01-01", "2025-02-01")


def _lists(monkeypatch, kind: str):
    """Two or three lists; the last one is a second load of the first (all or 8 of 10 lines, with its numbers) or a branch
    of its own whose figures merely look alike."""
    from autorag.tests import test_build_periods as base

    def rows_of(topic, number, first, after):
        rng = random.Random(f"{topic}-{1 if number == 2 and kind != 'branches' else number}")
        own = 1 if number == 2 and kind != "branches" else number
        amounts = rng.sample(range(10, 4000), 40)  # no amount twice: nothing to be taken for a line's own name
        rows = [(own * 1000 + i, (first + base.DAY * rng.randrange((after - first).days)).isoformat(), amount)
                for i, amount in enumerate(amounts)]
        return rows[:32] if number == 2 and kind == "partial" else rows

    monkeypatch.setattr(base, "rows_of", rows_of)
    return [("{t}_2025_01", *SPAN), ("{t}_2025_01_copy", *SPAN)]


@pytest.mark.parametrize("kind", ["full", "partial"])
@pytest.mark.parametrize("topic", ["gym", "bakery"])
def test_a_second_load_is_asked_and_counted_once_or_not_at_all(tmp_path, monkeypatch, topic, kind):
    lists = _lists(monkeypatch, kind)
    first, after = _d(SPAN[0]), _d(SPAN[1])
    world, outcome, approved, result, target = run(tmp_path, topic, lists, membership=("copy",))
    asked = [q for q in outcome.questions if any(c.id == "copy" for c in q.choices)]
    assert len(asked) == 1 and "same data twice" in asked[0].wording
    state, found = total(world, approved, result, target, first, after)
    assert state == "complete" and found == independent(world, first, after, leave=(f"{topic}_2025_01_copy",))
    (tmp_path / "open").mkdir()
    world, _outcome, approved, result, target = run(tmp_path / "open", topic, lists, membership=("dont_know",))
    assert total(world, approved, result, target, first, after)[0] != "complete"


@pytest.mark.parametrize("topic", ["gym", "workshop"])
def test_branches_with_alike_figures_are_not_taken_as_a_copy(tmp_path, monkeypatch, topic):
    lists = _lists(monkeypatch, "branches")
    _world, outcome, _approved, _result, _target = run(tmp_path, topic, lists)
    assert not [q for q in outcome.questions if any(c.id == "copy" for c in q.choices)]
