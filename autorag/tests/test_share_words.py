"""L5d: share, percentage and part of in the person's words, on invented tables (parcels handled by depots)."""

from __future__ import annotations

import unittest

from autorag.engine import plan_way
from autorag.engine import question_plan as qp

WORDS = qp.words_of_the_app()


def _entry(identifier, role, ops=(), *, kind="column", group=False, parents=(), name=""):
    return {"id": identifier, "kind": kind, "table": identifier.split(".")[0], "name": name or identifier.split(".")[-1],
            "role": role, "group": group, "operations": list(ops), "waiting": [], "meaning": "", "date": "",
            "parents": parents, "names": [], "ready": list(ops), "click": [], "needs_yes": [], "row": "", "usual_date": "",
            "many": {}}


def _depots():
    return [
        _entry("depot", "table", ["rows", "share"], kind="table"),
        _entry("depot.name", "group", ["different"], group=True),
        _entry("parcel", "table", ["rows", "share"], kind="table", parents=("depot",)),
        _entry("parcel.state", "group", ["different"], group=True, parents=("depot",)),
        _entry("parcel.city", "group", ["different"], group=True, parents=("depot",)),
        _entry("parcel.weight", "amount", ["sum", "average", "share"], parents=("depot",)),
        _entry("parcel.fill_percentage", "rate", ["average"], parents=("depot",)),
    ]


def _read(question, values=()):
    return [(f["operation"], f["column"], tuple(f["split"]), tuple(v["value"] for v in f["filters"]))
            for f, _ in plan_way.candidates(question, _depots(), list(values), WORDS)]


class SharesInTheirOwnWords(unittest.TestCase):
    def test_with_a_group(self) -> None:
        for question in ("What share of parcels does each state have?", "What percentage of parcels does each state have?",
                         "What part of the parcels has each state?"):
            self.assertIn(("share", "parcel", ("parcel.state",), ()), _read(question), question)

    def test_with_a_condition(self) -> None:
        self.assertIn(("share", "parcel", (), ("Lima",)),
                      _read("What percentage of parcels are in Lima?", [("parcel.city", "Lima")]))

    def test_with_both(self) -> None:
        self.assertIn(("share", "parcel", ("parcel.state",), ("Lima",)),
                      _read("What percentage of parcels in Lima has each state?", [("parcel.city", "Lima")]))

    def test_without_naming_the_things_the_records_of_the_group_are_shared_out(self) -> None:
        self.assertEqual(_read("What share does each state have?"), [("share", "parcel", ("parcel.state",), ())])
        self.assertIn(("share", "parcel", ("depot.name",), ()), _read("What share does each depot have?"))

    def test_a_figure_named_is_the_one_shared_out(self) -> None:
        self.assertIn(("share", "parcel.weight", ("parcel.state",), ()), _read("What is the share of total weight per state?"))

    def test_a_column_called_percentage_stays_a_column(self) -> None:
        read = _read("What is the average fill percentage per state?")
        self.assertIn(("average", "parcel.fill_percentage", ("parcel.state",), ()), read)
        self.assertFalse([r for r in read if r[0] == "share"])

    def test_a_count_is_still_a_count(self) -> None:
        self.assertIn(("rows", "parcel", ("parcel.state",), ()), _read("How many parcels are there per state?"))


if __name__ == "__main__":
    unittest.main()
