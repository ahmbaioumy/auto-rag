"""refuse36: a value found by loose matching is offered or named only when the rule for enough people (the one the calculation
uses, `min_persons_in_group`) lets it pass; else the reply is the one for a value that does not exist. Invented data."""

from __future__ import annotations

import functools
import re
import sqlite3
import unittest
from pathlib import Path
from typing import Any
from types import SimpleNamespace
from unittest import mock

from autorag.engine import answer_loop as al
from autorag.engine import ask_back as ab
from autorag.engine import loop_tools as lt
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
        message = re.sub(r"Last update: [^.]*\.", "", out.message)  # the two databases are built at different minutes
        return out.message_id, message, out.text, tuple((c.label, c.value) for c in out.choices)

    def test_the_person_s_row_rules_count(self) -> None:
        kerman = 12 * len(_CROWD) + 1  # the first customer of Kerman: the only one of that city this rule shows
        rule = pg.RowRule("analyst", f"{trm.SRC}/customers", pg.Effect.ALLOW,
                          (pg.Condition("customer_id", tuple(str(i) for i in range(1, kerman + 1))),))
        with mock.patch.object(trm, "AuthPolicySource", functools.partial(trm.AuthPolicySource, row_rules=(rule,))):
            narrow = self.engine(_ONE)
        got = self.reply(narrow, "how many customers from kerm", "r")
        self.assertNotIn("Kerman", str(got))
        self.assertIn("Tabriz", str(self.reply(narrow, "how many customers from tabr", "t")))  # a crowd under the rule too

    def test_did_you_mean_never_offers_it(self) -> None:
        ask = self.with_one._ask_back  # noqa: SLF001
        dimension = next(d for d in self.with_one.catalogue_now().model.dimensions if d.column == "city")
        for typed, stored, offered in (("Qazvim", "Qazvin", False), ("Kermen", "Kerman", True),
                                       ("Lakeside Harbr", "Lakeside Harbor", False), ("Silver Meadw", "Silver Meadow", True)):
            with self.subTest(typed=typed):
                question = f"how many customers from {typed}"
                vocabulary = SimpleNamespace(entries=[ab._Entry(tuple(stored.split()), "member")], known=set(),  # noqa: SLF001
                                             members=((dimension.id, stored),))
                read = [f.read for f in ask._fixes(question, vocabulary, "ann")]  # noqa: SLF001
                self.assertEqual(stored in read, offered, read)

    def test_the_ai_path_uses_and_offers_it_only_when_typed_in_full(self) -> None:
        engine = self.with_one
        dimension = next(d for d in engine.catalogue_now().model.dimensions if d.column == "city")
        members = ((dimension.id, "Qazvin"), (dimension.id, "Kerman"))
        def toolbox(question: str) -> Any:
            box = object.__new__(lt.Toolbox)  # the two places that name a member need no handoff and no query
            kept, few = engine.members_for_model(members, question, "ann")
            box.e, box.s = engine, SimpleNamespace(principal_id="ann", members=kept, few_values=few, question=question,
                                                   public_dimensions={})
            box._dimension = lambda raw: dimension  # noqa: SLF001
            return box
        def choices(question: str) -> str:
            box = toolbox(question)
            box.e = SimpleNamespace(_clean=lambda w: w, _click_refuses=lambda *a: False, _catalogue=engine.catalogue_now())
            return str(al.AnswerLoop._ask_choices(box, "group", question, None))  # noqa: SLF001
        chosen = [{"dimension": dimension.id, "member": "Qazvin"}]
        with self.assertRaises(lt.ToolError) as refused:
            toolbox("how many customers from qazv")._filters(chosen)  # noqa: SLF001
        self.assertEqual(refused.exception.why, lt.WHY_UNKNOWN_MEMBER)  # as for a member that does not exist
        self.assertEqual(len(toolbox("how many customers from Qazvin")._filters(chosen)), 1)  # noqa: SLF001
        self.assertNotIn("Qazvin", choices("how many customers by city"))
        self.assertIn("Kerman", choices("how many customers by city"))
        self.assertIn("Qazvin", choices("customers from Qazvin by city"))

    def _box(self, question: str, notes: tuple[Any, ...]) -> Any:
        """A toolbox whose grouped read gives no line for any city (`notes`: what the core said about it)."""
        engine = self.with_one
        dimension = next(d for d in engine.catalogue_now().model.dimensions if d.column == "city")
        box = object.__new__(lt.Toolbox)
        kept, few = engine.members_for_model(((dimension.id, "Qazvin"), (dimension.id, "Kerman")), question, "ann")
        box.e = SimpleNamespace(_clean=lambda w: w, _catalogue=SimpleNamespace(
            metrics=(SimpleNamespace(metric_id="m"),), model=SimpleNamespace(dimensions=(dimension,), measures=())),
            thinking=None)
        box.s = SimpleNamespace(principal_id="ann", question=question, result_kinds={}, result_complete={}, result_groups={},
                                result_group_totals={}, result_notes={}, restricted_names=(),
                                members=kept, few_values=few)
        read = (SimpleNamespace(answer_notes=notes), [], None, lt.VALUE)
        box._dimension = lambda raw: dimension  # noqa: SLF001
        box._spec = lambda args: box.cat.metrics[0]  # noqa: SLF001
        box._filters = lambda raw: ()  # noqa: SLF001
        box._period = lambda *a: lt.Period(None, None, "all")  # noqa: SLF001
        box._figures = lambda *a, **k: read  # noqa: SLF001
        box._quietly = lambda call: read  # noqa: SLF001
        box._row_filter = lambda table: None  # noqa: SLF001
        box._tables = lambda spec: ()  # noqa: SLF001
        box._cell = lambda ref, spec, filters, *a, **k: SimpleNamespace(ref=ref, state=lt.NO_DATA, filters=filters)  # noqa: SLF001
        box._out = lambda cells, **k: [f.value for cell in cells for f in cell.filters]  # noqa: SLF001
        def no_total(*a: Any) -> Any:
            from autorag.engine.answer_engine import MSG_MEMBER_NOT_PLANNED
            raise lt.ToolError(MSG_MEMBER_NOT_PLANNED)
        box._value_cell = no_total  # noqa: SLF001
        return box

    def test_a_breakdown_and_its_notes_never_name_it(self) -> None:
        hidden = (SimpleNamespace(kind="persons_too_few"),)
        for question, notes, named in (("customers by city", (), ["Kerman"]),
                                       ("customers from Qazvin by city", (), ["Qazvin", "Kerman"]),
                                       ("customers by city", hidden, [])):
            with self.subTest(question=question, hidden=bool(notes)):
                box = self._box(question, notes)
                with mock.patch.object(lt, "spec_additive", return_value=False):
                    self.assertEqual(box.breakdown({"dimension": "city"}, "r"), named)
                self.assertFalse(box.s.result_complete["r"])
                cell = SimpleNamespace(measure_id="m", tables=(), filters=(),
                                       period=SimpleNamespace(bounds=1, start=None, end=None, unit="all"))
                self.assertEqual([m for _, empty, _ in box.members_without_data(cell) for m in empty], named)

    def test_the_model_s_shown_thoughts_never_name_it(self) -> None:
        loop = SimpleNamespace(thinking=SimpleNamespace(show_thoughts=True), e=SimpleNamespace(
            _gate=SimpleNamespace(mask_output=lambda text, hidden_names: text)))
        for question, thought, shown in (("customers from qazv", "they mean Qazvin", False),
                                         ("customers from qazv", "they mean QAZ\nvin", False),
                                         ("customers from kerm", "they mean Kerman", True),
                                         ("customers from Qazvin", "they mean Qazvin", True)):
            with self.subTest(question=question):
                self.assertEqual(al.AnswerLoop._thoughts(loop, [thought], self._box(question, ())),  # noqa: SLF001
                                 thought if shown else "")

    def test_a_list_of_places_and_a_model_reading(self) -> None:
        engine = self.with_one
        way, catalogue = engine._plan_way, engine.catalogue_now()  # noqa: SLF001
        entries = way._listing(catalogue, "ann")  # noqa: SLF001
        known = {e["id"]: e for e in entries}
        for value, question, shown in (("Qazvin", "customers from qazv", False), ("Qazvin", "customers from Qazvin", True),
                                       ("Kerman", "customers from kerm", True)):
            with self.subTest(question=question):
                form = {"operation": "rows", "column": "customers", "split": [], "year": 0, "month": 0, "top": 0,
                        "filters": [{"column": "customers.city", "value": value}]}
                forms, _ = way._placed(catalogue, form, [("customers.city", value)], known, "ann",  # noqa: SLF001
                                       question=question)
                self.assertEqual(bool(forms), shown)
                self.assertEqual(way._few(form, question, "ann"), not shown)  # noqa: SLF001 - what every button passes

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
