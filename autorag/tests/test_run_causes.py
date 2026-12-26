"""run-layer L2b part B: the causes of CAUSES.txt, each on invented columns (red before)."""

from __future__ import annotations

import unittest
from typing import Any

from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import person_evidence as pe
from autorag.engine.config import ConfigService

_S = gm.Settings.read(ConfigService())


def _info(name: str, kind: str, **more: Any) -> discovery.ColumnInfo:
    return discovery.ColumnInfo(name=name, type_name=kind, nullable=True, ordinal=0, **more)


def _role(info: discovery.ColumnInfo, keyed: bool = False, strong: bool = False) -> str:
    return gm._role(info.name, info, _S, False, strong, keyed)  # noqa: SLF001


def _looks(kind: str, values: list[Any]) -> str:
    info = discovery.TableInfo(schema_name="main", name="widgets", columns=[_info("c", kind, distinct_count=len(set(values)))],
                               row_count=len(values))
    pe.judge([info], {("main", "widgets", "c"): values}, (), ConfigService())
    return info.columns[0].looks


class CausesTest(unittest.TestCase):
    def test_a_number_of_something_is_a_count_and_a_number_of_a_thing_is_not(self) -> None:
        for name in ("number_of_seats", "num_students", "NumberOfPages"):
            with self.subTest(name=name):
                self.assertNotEqual(_role(_info(name, "INTEGER")), gm.R_ID)
        for name in ("order_number", "phone_no", "house_nr"):
            with self.subTest(name=name):
                self.assertEqual(_role(_info(name, "INTEGER")), gm.R_ID)

    def test_count_words_are_quantities(self) -> None:
        for name in ("views", "vote_count", "wins", "laps", "enrolled"):
            with self.subTest(name=name):
                self.assertEqual(_role(_info(name, "INTEGER")), gm.R_QUANTITY)

    def test_a_date_that_is_part_of_a_key_stays_a_date_and_unique_text_is_no_identifier(self) -> None:
        self.assertEqual(_role(_info("shift_day", "DATE"), keyed=True, strong=True), gm.R_DATE)
        self.assertNotEqual(_role(_info("homepage", "TEXT"), keyed=True), gm.R_ID)
        self.assertEqual(_role(_info("part", "TEXT"), keyed=True, strong=True), gm.R_ID)

    def test_what_the_values_look_like(self) -> None:
        self.assertEqual(_looks("TEXT", [f"AG-{i:04d}" for i in range(40)]), "code")
        self.assertEqual(_looks("TEXT", [str(i * 3) for i in range(37)] + ["n/a", "-", "?"]), "number_text")
        self.assertEqual(_looks("TEXT", [f"A long remark about item {i} that goes on and on until it is surely free text" for i in range(20)]), "text")
        self.assertEqual(_role(_info("agency", "TEXT", looks="code")), gm.R_ID)
        self.assertEqual(_role(_info("speed", "TEXT", looks="number_text")), gm.R_UNKNOWN)
        self.assertEqual(_role(_info("remark", "TEXT", looks="text")), gm.R_TEXT)
        self.assertEqual(_role(_info("title", "TEXT")), gm.R_NAME)

    def test_one_row_of_a_table_does_not_cut_a_word(self) -> None:
        for label, one in (("statuses", "status"), ("status", "status"), ("analysis", "analysis"), ("address", "address"),
                           ("orders", "order")):
            with self.subTest(label=label):
                self.assertEqual(gm._one_of(label, _S), one)  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
