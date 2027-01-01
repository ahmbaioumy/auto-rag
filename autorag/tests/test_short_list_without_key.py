"""A short list of places without a primary key is judged as one with a key: its names can be asked. A short table that is
no list (no column differs on every line), or one about persons, stays closed."""
from __future__ import annotations

from types import SimpleNamespace

from autorag.engine import discovery


def _needed(name: str, column: str, one_each: bool, key: tuple[str, ...] = (), judged: bool = False) -> int:
    from autorag.engine.config import ConfigService

    svc = ConfigService()
    scanner = SimpleNamespace(cfg=svc.load(), svc=svc, judged_at_source=judged)
    table = SimpleNamespace(name=name, primary_key=key, columns=[SimpleNamespace(name=column)])
    owner = next(v for v in vars(discovery).values() if isinstance(v, type) and "_min_rows" in vars(v))
    return owner._min_rows(scanner, table, 4, column, (), one_each)  # noqa: SLF001


def test_a_short_list_without_a_key_is_checked_like_one_with_a_key():
    assert _needed("depot", "zone_label", True) == _needed("depot", "zone_label", False, ("depot_id",)) == 1


def test_no_list_and_persons_stay_closed():
    assert _needed("depot", "zone_label", False) > 1
    assert _needed("customer", "zone_label", True) > 1


def test_the_apps_own_published_layer_was_judged_at_the_real_source():
    assert _needed("customer", "zone_label", False, judged=True) == 0


def test_one_line_each():
    owner = next(v for v in vars(discovery).values() if isinstance(v, type) and "_one_line_each" in vars(v))
    assert owner._one_line_each({"d0": 4, "d1": 2, "c0": 4}, 4)  # noqa: SLF001
    assert not owner._one_line_each({"d0": 3, "c0": 4}, 4)  # noqa: SLF001
