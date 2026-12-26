"""Sol r9s point 1: the number of rows of a table is COUNT(*), never the count of one column (a value left empty after the Build
must not take the row away)."""
from __future__ import annotations

import sqlite3
import unittest

from autorag.tests import test_run_catalog as tc


class _Notes(tc._Shop):  # noqa: SLF001 - the same shop, plus a table without a key
    def __init__(self, case: unittest.TestCase) -> None:
        build = tc._shop  # noqa: SLF001

        def with_notes(path):
            out = build(path)
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE tickets (status TEXT)")
            conn.executemany("INSERT INTO tickets VALUES (?)", [("t%d" % (i % 30),) for i in range(90)])
            conn.commit()
            conn.close()
            return out

        tc._shop = with_notes  # noqa: SLF001
        try:
            super().__init__(case)
        finally:
            tc._shop = build  # noqa: SLF001


class RowCountTest(tc.CalculateTest):
    def setUp(self) -> None:
        shop, tc._Shop = tc._Shop, _Notes  # noqa: SLF001
        try:
            super().setUp()
        finally:
            tc._Shop = shop  # noqa: SLF001

    def test_a_row_with_an_empty_value_after_the_build_is_still_counted(self) -> None:
        with sqlite3.connect(self.world.db) as conn:
            conn.execute("INSERT INTO tickets VALUES (NULL)")
        self._close(self._rows(tc._plan("rows", "tickets")), self._sql("SELECT COUNT(*) FROM tickets"))  # noqa: SLF001


for _name in [n for n in vars(tc.CalculateTest) if n.startswith("test_")]:
    setattr(RowCountTest, _name, None)  # run once, in their own file
del _name


if __name__ == "__main__":
    unittest.main()
