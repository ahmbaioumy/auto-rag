"""ci7: a column the admin masks BY NAME stays masked whatever the query calls its result column (its original name decides)."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import unittest

from autorag.engine import answer_factory as af
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.engine.sensitive import build_policy
from autorag.tests import test_g4_engine as te

# invented member names that no value pattern recognises: only the column's name can mask them
_MEMBERS = ("North", "South")


class _AdminPattern:
    """The installed settings plus the admin's own masked column name."""

    def __init__(self, config: object, column: str) -> None:
        self._config, self._column = config, column

    def get(self, key: str) -> object:
        return [self._column] if key == "auto_build.sensitive_name_patterns" else self._config.get(key)  # type: ignore[attr-defined]


def _world(case: unittest.TestCase, dimension: str, column: str = "value") -> te.World:
    rows = mb.MetricSpec("ROWS", "v", "COUNT(talk)", None, ("row count",), "count", "Row count")
    world = te.World(case, extra_metrics=(rows,))
    conn = sqlite3.connect(world.db)
    conn.execute(f"ALTER TABLE obs ADD COLUMN {column} TEXT")
    conn.execute(f"UPDATE obs SET {column} = CASE row_id WHEN 'R1' THEN 'North' ELSE 'South' END")
    conn.commit()
    conn.close()
    catalogue = world.engine._catalogue
    model = dataclasses.replace(catalogue.model, dimensions=(mg.Dimension(dimension, "obs", column, column_type="nvarchar"),))
    world.engine._catalogue = dataclasses.replace(catalogue, model=model, dimension_values=_MEMBERS,
                                                  members=tuple((dimension, name) for name in _MEMBERS))
    service = ConfigService()
    world.engine._sensitive = build_policy(_AdminPattern(service.load(), column), service)  # type: ignore[arg-type]
    return world


class MaskByOriginTests(unittest.TestCase):
    def _breakdown_shows_no_member(self, dimension: str, column: str = "value") -> None:
        world = _world(self, dimension, column)
        out = world.ask(f"Show row count by {dimension}")
        shown = json.dumps(dataclasses.asdict(out), default=str)  # text, message, scope, "How I got this" lines, notes
        logged = json.dumps(world.events(), default=str)
        for name in _MEMBERS:
            self.assertNotIn(name, shown)
            self.assertNotIn(name, logged)

    def test_a_masked_column_named_like_the_figure_is_not_shown_as_a_group(self) -> None:
        self._breakdown_shows_no_member("value")

    def test_a_masked_column_behind_another_dimension_name_is_not_shown(self) -> None:
        self._breakdown_shows_no_member("region", "nickname")

    def test_members_of_a_masked_column_are_never_listed(self) -> None:
        world = _world(self, "region", "nickname")
        found = af.list_members(
            world.connector, world.engine._catalogue.model, gate=world.gate, principal_id="ann", source_id="src",
            release=lambda rows: af.ae.release_result(rows, {}, policy=world.engine._sensitive, audit=world.audit))
        self.assertEqual(found, ())


if __name__ == "__main__":
    unittest.main()
