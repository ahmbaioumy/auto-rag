"""refuse36: a value found by loose matching is offered or named only when the rule for enough people (the one the calculation
uses, `min_persons_in_group`) lets it pass; else the reply is the one for a value that does not exist. Invented data."""

from __future__ import annotations

import functools
import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag.engine import policy_gate as pg
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_CROWD = ("Tabriz", "Shiraz", "Mashhad", "Yazd")
_ONE = ("Qazvin", "Orléans", "Isfahan", "Lakeside Harbor", "Gardens")  # one person each
_MANY = ("Kerman", "Nürnberg", "Bushehr", "Silver Meadow", "Orchards")  # a crowd each
# (what is asked of the one-person value, the same way of asking for the value of a crowd)
_LOOSE = (("qazv", "kerm"), ("orleans", "nurnberg"), ("Isfahen", "Busheer"), ("harbor", "meadow"), ("garden", "orchard"))


def _db(path: Path, ones: tuple[str, ...]) -> Path:
    towns = [*(t for t in (*_CROWD, *_MANY) for _ in range(12)), *ones]
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, "
                     "last_name TEXT NOT NULL, birth_date DATE NOT NULL, city TEXT NOT NULL)")
        conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?)",
                         [(i, f"First{i}", f"Last{i}", f"19{50 + i % 45}-0{1 + i % 9}-1{i % 9}", town)
                          for i, town in enumerate(towns, 1)])
    return path


class AOnePersonValue(unittest.TestCase):
    def engine(self, ones: tuple[str, ...]) -> Any:
        world = trm._World(self)  # noqa: SLF001
        world.db = _db(world.root / "people.sqlite", ones)
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg = world.svc.load()
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        return world.engine(auth)

    @staticmethod
    def reply(engine: Any, question: str, chat: str) -> tuple[Any, ...]:
        out = engine.answer(question, "ann", conversation_id=chat, without_ai=True)
        return out.message_id, out.message, out.text, tuple((c.label, c.value) for c in out.choices)

    def test_the_person_s_row_rules_count(self) -> None:
        kerman = 12 * len(_CROWD) + 1  # the first customer of Kerman: the only one of that city this rule shows
        rule = pg.RowRule("analyst", f"{trm.SRC}/customers", pg.Effect.ALLOW,
                          (pg.Condition("customer_id", tuple(str(i) for i in range(1, kerman + 1))),))
        with mock.patch.object(trm, "AuthPolicySource", functools.partial(trm.AuthPolicySource, row_rules=(rule,))):
            narrow = self.engine(_ONE)
        got = self.reply(narrow, "how many customers from kerm", "r")
        self.assertNotIn("Kerman", str(got))
        self.assertIn("Tabriz", str(self.reply(narrow, "how many customers from tabr", "t")))  # a crowd under the rule too

    def setUp(self) -> None:
        self.with_one = self.engine(_ONE)
        self.without = self.engine(("Tabriz",) * len(_ONE))  # the same rows; those values stand nowhere

    def test_the_reply_is_the_one_for_a_value_that_does_not_exist(self) -> None:
        said = [*(one for one, _ in _LOOSE), "Qazvin", "Orléans"]
        for i, word in enumerate(said):
            for question in (f"how many customers from {word}", f"number of customers in {word}"):
                with self.subTest(question=question):
                    got = self.reply(self.with_one, question, f"c{i}")
                    want = self.reply(self.without, question, f"c{i}")
                    if word not in _ONE:  # typed in full by the user: the calculation itself answers that
                        self.assertEqual(got, want)
                    else:
                        self.assertEqual(got[3], want[3])

    def test_a_follow_up(self) -> None:
        for i, (word, _) in enumerate(_LOOSE):
            with self.subTest(word=word):
                for engine in (self.with_one, self.without):
                    self.reply(engine, "how many customers from Kerman", f"f{i}")
                self.assertEqual(self.reply(self.with_one, f"and from {word}?", f"f{i}"),
                                 self.reply(self.without, f"and from {word}?", f"f{i}"))

    def test_a_crowd_is_still_offered(self) -> None:
        offered = [many for (_, many), stored in zip(_LOOSE, _MANY)
                   if any(stored in value for *_, choices in [self.reply(self.with_one, f"how many customers from {many}", many)]
                          for _, value in choices)]
        self.assertTrue(offered, "no loose way of asking reaches the value of a crowd")


if __name__ == "__main__":
    unittest.main()
