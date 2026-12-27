"""The column the question names gets the value or the group; one word is a value or a date, never both unasked. Two
invented databases, through the offer (a card, never a number)."""
from __future__ import annotations

import unittest
from unittest import mock

from autorag.engine import plan_way
from autorag.tests.test_plan_way import _entry, _Offer


def _column(i, role="group", parents=(), date="made_on"):
    ops = ["different"] if role == "group" else ["last"] if role == "date" else ["sum", "average"]
    return dict(_entry(i, role, ops, group=role == "group", date=date), parents=tuple(parents),
                name=i.split(".")[-1].replace("_", " "))


def _table(name, parents=(), date="made_on"):
    return dict(_entry(name, "unknown", ["rows"], kind="table", date=date), name=name, parents=tuple(parents))


# (entries, the stored values, the flags, the flag named, table with city, other table with city, event verb)
def _workshop():
    return [_table("gadgets", date=""), *(_column(f"gadgets.{c}", date="") for c in
                                          ("Alarm_Fitted", "Battery_Included", "Child_Safe", "Waterproof")),
            _table("clients", date=""), _column("clients.city", date=""), _table("depots", date=""),
            _column("depots.city", date=""),
            _table("parcels", date="made_on"), _column("parcels.state"), _column("parcels.made_on", "date"),
            _column("parcels.sent_date", "date")]


def _clinic():
    return [_table("rooms", date=""), *(_column(f"rooms.{c}", date="") for c in
                                        ("Window_Facing", "Step_Free", "Air_Cooled", "Sound_Proof")),
            _table("patients", date=""), _column("patients.town", date=""), _table("branches", date=""),
            _column("branches.town", date=""),
            _table("visits", date="booked_on"), _column("visits.phase", date="booked_on"),
            _column("visits.booked_on", "date", date="booked_on"),
            _column("visits.closed_date", "date", date="booked_on")]


class TheNamedColumn(_Offer):
    def read(self, entries, question, values):
        self.entries = entries
        self.way.engine.places_of = lambda found, counted: (
            [c for c in found if c.rsplit(".", 1)[0] == counted],
            sorted(found, key=lambda c: (c.rsplit(".", 1)[0] != counted, c)))
        patcher = mock.patch.object(self.way, "_values", lambda *a: list(values))
        patcher.start()
        self.addCleanup(patcher.stop)
        out = self.way.offer(question, "ann", "c")
        return out, [c.value for c in (out.choices if out else ())][:-1]

    def test_a_value_goes_to_the_named_column(self) -> None:
        for shop, table, flags in ((_workshop(), "gadgets", ("Alarm Fitted", "Waterproof")),
                                   (_clinic(), "rooms", ("Window Facing", "Sound Proof"))):
            values = [(e["id"], "TRUE") for e in shop if e["table"] == table and e["kind"] == "column"]
            for flag in (*flags,):
                question = f"How many {table} where {flag.lower()} is TRUE?"
                with self.subTest(question=question):
                    out, buttons = self.read(shop, question, values)
                    self.assertEqual(len(buttons), 1, out)
                    self.assertIn(f"{flag} of {table} is TRUE", buttons[0])
            with self.subTest(table=table, named="none"):
                out, buttons = self.read(shop, f"How many {table} are TRUE?", values)
                self.assertGreater(len(buttons), 1, out)

    def test_a_group_goes_to_the_named_table(self) -> None:
        for shop, table, other, column in ((_workshop(), "clients", "depots", "city"),
                                           (_clinic(), "patients", "branches", "town")):
            for question, wanted in ((f"Which {column} of {table} has the most {table}?", table),
                                     (f"Which {column} has the most {table}?", table),
                                     (f"Which {column} of {other} has the most {other}?", other)):
                with self.subTest(question=question):
                    out, buttons = self.read(shop, question, [])
                    self.assertTrue(buttons, out)
                    self.assertIn(f"for each {column} of {wanted}", buttons[0])

    def test_one_word_is_a_value_or_a_date(self) -> None:
        for shop, table, state, word, date in ((_workshop(), "parcels", "state", "Sent", "sent date"),
                                               (_clinic(), "visits", "phase", "Closed", "closed date")):
            question = f"How many {table} were {word.lower()} in 2025?"
            with self.subTest(question=question):
                out, buttons = self.read(shop, question, [(f"{table}.{state}", word)])
                self.assertEqual(len(buttons), 2, out)
                self.assertNotIn(f"is {word}", buttons[0])
                self.assertIn(date, buttons[0])
                self.assertIn(f"{state} of {table} is {word}", buttons[1])
                self.assertNotIn(date, buttons[1])


del _Offer
if __name__ == "__main__":
    unittest.main()
