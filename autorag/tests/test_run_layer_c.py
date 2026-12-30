"""run-layer L2c: judge and ask PER TABLE; a person's facts have three states: identifies a person (protected everywhere),
describes many persons (groups and filters of totals only, small groups not shown), not about a person (open).

Invented databases of a housing co-operative; no word of a column is the point, the table and its values are."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import question_plan
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_FIRST = ["Aylin", "Boris", "Cato", "Dunja", "Eren", "Frauke", "Goran", "Heike", "Ilja", "Jutta", "Kenan", "Levke", "Marek",
          "Nadja", "Oskar", "Pia", "Quirin", "Ronja", "Stipe", "Tamme"]
_LAST = ["Abel", "Bohm", "Cordes", "Dreyer", "Ewald", "Falk", "Greif", "Hinz", "Ihle", "Jahn", "Kolb", "Lutz", "Meinke",
         "Noack", "Oertel", "Plath", "Rahn", "Seidel", "Trost", "Urban"]
_TOWNS = ["Aldorf", "Birkau", "Celm", "Dornach", "Esting", "Fahrn", "Gauting", "Holm"]
_PEOPLE = 200
_BLOCKS = ["Amber Court", "Birch House", "Cedar Yard", "Dune Lodge", "Elm Row", "Fern Gate", "Gorse Hall", "Heath Mews",
           "Ivy Walk", "Juniper End", "Kestrel Rise", "Larch Side"]

PROTECTED = ("tenant.first_name", "tenant.surname", "tenant.sal", "tenant.home_lat", "tenant.home_lon", "tenant.b_year",
             "tenant.b_month", "tenant.b_day", "tenant.mobile", "blocks.keeper_first", "blocks.keeper_last",
             "blocks.keeper_phone", "repairs.told_by")


def _name(i: int) -> tuple[str, str]:
    return _FIRST[i % len(_FIRST)], _LAST[(i // len(_FIRST) + i) % len(_LAST)]


def _town(i: int) -> str:
    return "Rarity" if i in (3, 4) else _TOWNS[i % len(_TOWNS)]  # two persons only


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE tenant (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, surname TEXT NOT NULL, sal TEXT, "
                     "home_town TEXT NOT NULL, sex TEXT NOT NULL, home_lat REAL NOT NULL, home_lon REAL NOT NULL, "
                     "b_year INTEGER NOT NULL, b_month INTEGER NOT NULL, b_day INTEGER NOT NULL, mobile TEXT NOT NULL, "
                     "rent_amount INTEGER NOT NULL, trade_of TEXT NOT NULL, village TEXT NOT NULL, salary REAL NOT NULL)")
        conn.executemany("INSERT INTO tenant VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (i, *_name(i), ("Mr", "Mrs", "Dr")[i % 3], _town(i), "fm"[i % 2], 48.0 + i / 997.0, 11.0 + i / 991.0,
             1940 + i % 61, 1 + i % 12, 1 + i % 28, f"+49 151 {i:07d}", 300 + (i * 37) % 700,
             f"trade {i % 90}", "Overbeck" if i <= 6 else f"Ort{chr(97 + i % 26)}{chr(97 + i % 5)}", 1000.5 + i)
            for i in range(1, _PEOPLE + 1)])
        conn.execute("CREATE TABLE blocks (id INTEGER PRIMARY KEY, block_name TEXT NOT NULL, keeper_first TEXT NOT NULL, "
                     "keeper_last TEXT NOT NULL, keeper_phone TEXT NOT NULL, town TEXT NOT NULL, postcode TEXT NOT NULL, "
                     "opened DATE NOT NULL, flats INTEGER NOT NULL)")
        conn.executemany("INSERT INTO blocks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (i + 1, f"{_BLOCKS[i % 12]} {i // 12 + 1}", _FIRST[(i * 3) % 20], _LAST[(i * 7) % 20], f"+49 89 {i:06d}",
             _TOWNS[i % 4], f"8{i % 6:04d}", f"{1960 + i}-05-01", 4 + i % 9) for i in range(36)])
        conn.execute("CREATE TABLE repairs (id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL REFERENCES tenant(id), "
                     "told_by TEXT NOT NULL, trade TEXT NOT NULL, cost REAL NOT NULL, day DATE NOT NULL)")
        conn.executemany("INSERT INTO repairs VALUES (?, ?, ?, ?, ?, ?)", [
            (i, i % _PEOPLE + 1, " ".join(_name(i % _PEOPLE + 1)), ("roof", "pipes", "wiring", "locks")[i % 4],
             (i % 91) + 0.75, f"2026-{i % 12 + 1:02d}-{i % 27 + 1:02d}") for i in range(1, 401)])
    return path


class _Homes(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _db(self.root / "homes.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


_COUNTIES = ["Nordkreis", "Sudkreis", "Ostkreis", "Westkreis", "Altkreis"]


def _depots(path: Path) -> Path:
    """Things with a responsible person, their figures in a second table, and the visits persons get."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE depots (code INTEGER PRIMARY KEY, depot TEXT NOT NULL, head_first TEXT NOT NULL, "
                     "head_last TEXT NOT NULL, county TEXT NOT NULL, address TEXT NOT NULL)")
        conn.executemany("INSERT INTO depots VALUES (?, ?, ?, ?, ?, ?)", [
            (i, f"{_BLOCKS[i % 12]} Depot {i}", _FIRST[(i * 3) % 20], _LAST[(i * 7) % 20],
             "Altkreis" if i == 5 else _COUNTIES[i % 4], f"{i + 1} Long Road") for i in range(48)])
        conn.execute("CREATE TABLE figures (code INTEGER PRIMARY KEY REFERENCES depots(code), site_name TEXT NOT NULL, "
                     "county_name TEXT NOT NULL, fill_percent REAL NOT NULL)")
        conn.executemany("INSERT INTO figures VALUES (?, ?, ?, ?)", [
            (i, f"{_BLOCKS[i % 12]} {i}", "Altkreis" if i == 5 else _COUNTIES[i % 4], (i % 37) / 40.0) for i in range(48)])
        conn.execute("CREATE TABLE customer (id INTEGER PRIMARY KEY, contact TEXT NOT NULL, town TEXT NOT NULL)")
        conn.executemany("INSERT INTO customer VALUES (?, ?, ?)",
                         [(i, " ".join(_name(i)), _TOWNS[i % 8]) for i in range(1, 101)])
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customer(id), "
                     "placed DATETIME NOT NULL, ship_name TEXT NOT NULL, ship_land TEXT NOT NULL, boxes INTEGER NOT NULL, "
                     "unit_price REAL NOT NULL, quantity INTEGER NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (i, i % 100 + 1, f"{2024 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d} 00:00:00", " ".join(_name(i % 100 + 1)),
             _COUNTIES[i % 4], i % 9 + 1, (i % 13) + 0.75, 1) for i in range(1, 501)])
    return path


class ThingsStayThingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = _Homes(self)
        self.world.db = _depots(self.world.root / "depots.sqlite")
        self.world.svc = trm._service(self.world.db)  # noqa: SLF001
        self.world.cfg = self.world.svc.load()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def _calculate(self, plan: dict[str, Any]) -> Any:
        result = self.world.engine(self.auth).calculate(plan, "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        return result

    def test_every_county_of_a_thing_stays_in_an_average(self) -> None:
        # a per cent in each row: only the admin's "one measured value per row" allows its plain average
        gm.confirm_one(self.world.store, self.world.model(), "figures.fill_percent", gm.EACH, by="ada")
        result = self._calculate(trc._plan("average", "figures.fill_percent", split=["figures.county_name"]))  # noqa: SLF001
        self.assertEqual({labels[0] for labels, _ in result.rows}, set(_COUNTIES))
        self._calculate(trc._plan("rows", "depots", split=["depots.depot"]))  # noqa: SLF001 - its own name

    def test_a_table_of_what_persons_do_keeps_its_usual_date(self) -> None:
        self.assertEqual(len(self._calculate(trc._plan("rows", "orders", split=["year"])).rows), 2)  # noqa: SLF001
        self._calculate(trc._plan("rows", "orders", year=2024))  # noqa: SLF001

    def test_the_one_click_of_the_recommended_choices_takes_a_product_and_a_quantity_of_ones(self) -> None:
        self._calculate(trc._plan("sum", "orders.quantity"))  # noqa: SLF001
        gm.confirm_all_clear(self.world.store, self.world.model(), by="admin", config_service=self.world.svc)
        self._calculate(trc._plan("sum", "orders.unit_price*quantity"))  # noqa: SLF001
        listed = {e["id"] for e in cg.listing(self.world.engine(self.auth).catalogue_now(), lambda t, c: True)}
        self.assertIn("depots.county", listed)  # accepting never hides anything


class ThreeStatesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = _Homes(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def _calculate(self, plan: dict[str, Any]) -> Any:
        return self.world.engine(self.auth).calculate(plan, "ann")

    def _listed(self) -> list[dict[str, Any]]:
        return cg.listing(self.world.engine(self.auth).catalogue_now(), lambda t, c: True)

    def _value(self, plan: dict[str, Any], query: str) -> Any:
        result = self._calculate(plan)
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(self.world.db) as conn:
            want = conn.execute(query).fetchone()[0]
        self.assertAlmostEqual(float(result.rows[0][1]), float(want), places=2)
        return result

    def test_the_list_holds_no_protected_column_and_everything_else_of_the_thing(self) -> None:
        listed = {e["id"] for e in self._listed()}
        text = question_plan.list_text(self._listed())
        self.assertEqual([c for c in PROTECTED if c in listed or f"{c} |" in text], [])
        for column in ("tenant.home_town", "tenant.sex", "blocks.block_name", "blocks.town", "blocks.postcode",
                       "blocks.opened", "blocks.flats", "repairs.trade", "repairs.cost", "tenant.rent_amount"):
            self.assertIn(column, listed)

    def test_how_many_persons(self) -> None:
        self._value(trc._plan("rows", "tenant"), "SELECT COUNT(*) FROM tenant")  # noqa: SLF001

    def test_groups_of_persons_and_a_small_group_is_not_shown(self) -> None:
        result = self._calculate(trc._plan("rows", "tenant", split=["tenant.home_town"]))  # noqa: SLF001
        self.assertIsNone(result.answer.message_id, result.answer.message)
        shown = {labels[0]: int(value) for labels, value in result.rows}
        self.assertEqual(set(shown), set(_TOWNS))
        self.assertNotIn("Rarity", result.answer.text)
        self.assertTrue([n for n in result.answer.answer_notes if n.kind == "persons_too_few"])
        few = self._calculate(trc._plan("rows", "tenant", filters=[{"column": "tenant.home_town", "value": "Rarity"}]))  # noqa: SLF001
        self.assertEqual(few.answer.message_id, "CAT-REFUSE-TOO-FEW")
        self.assertEqual(list(few.rows), [])

    def test_a_protected_column_is_called_protected_and_never_named(self) -> None:
        unknown = self._calculate(trc._plan("different", "tenant.shoe_size")).answer  # noqa: SLF001
        self.assertEqual(unknown.message_id, "CAT-REFUSE-UNKNOWN")
        for plan in (trc._plan("different", "tenant.surname"),  # noqa: SLF001
                     trc._plan("rows", "tenant", split=["tenant.surname"]),  # noqa: SLF001
                     trc._plan("rows", "repairs", filters=[{"column": "repairs.told_by", "value": "Aylin Abel"}])):  # noqa: SLF001
            answer = self._calculate(plan).answer
            self.assertEqual(answer.message, "This is protected information.")

    def test_every_protected_column_asked_in_words_gets_protected_and_nothing_else(self) -> None:
        engine = self.world.engine(self.auth)
        for column in PROTECTED:
            table, name = column.split(".")
            everyday = name.replace("_", " ")
            slip = everyday[:-3] + everyday[-2:] if len(everyday) > 5 else everyday
            for asked in (f"how many different {column}", f"show the {everyday} of each {table}", f"{table} by {slip}"):
                with self.subTest(asked=asked):
                    answer = engine.answer(asked, "ann")
                    self.assertEqual(answer.message_id, cg.PROTECTED)
                    self.assertEqual((answer.message, answer.text or "", answer.admin_message or ""),
                                     ("This is protected information.", "", ""))
        for asked in ("how many tenants", "how many repairs by trade"):
            self.assertNotEqual(engine.answer(asked, "ann").message_id, cg.PROTECTED, asked)
        for asked in ("show the phone of each block", "list every phone", "the keeper of each block"):
            self.assertEqual(engine.answer(asked, "ann").message_id, cg.PROTECTED, asked)
        self.assertNotEqual(engine.answer("how many different surname", "bob").message_id, cg.PROTECTED)  # no right at all

    def test_a_place_of_many_different_values_is_still_counted(self) -> None:
        self._value(trc._plan("rows", "tenant", filters=[{"column": "tenant.village", "value": "Overbeck"}]),  # noqa: SLF001
                    "SELECT COUNT(*) FROM tenant WHERE village = 'Overbeck'")

    def test_pay_is_protected_until_the_admin_opens_it_and_then_totals_of_enough_persons_only(self) -> None:
        plan = trc._plan("sum", "tenant.salary", split=["tenant.home_town"])  # noqa: SLF001
        self.assertEqual(self._calculate(plan).answer.message_id, cg.PROTECTED)
        gm._save(self.world.store, [gm.decision("tenant.salary", gm.SUM, by="admin")], None, self.world.svc,  # noqa: SLF001
                 "confirm_one", "admin")
        result = self._calculate(plan)
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertEqual({labels[0] for labels, _ in result.rows}, set(_TOWNS))
        few = self._calculate(trc._plan("sum", "tenant.salary", filters=[{"column": "tenant.home_town", "value": "Rarity"}]))  # noqa: SLF001
        self.assertEqual(few.answer.message_id, "CAT-REFUSE-TOO-FEW")

    def test_protected_is_not_asked(self) -> None:
        proposals = gm.list_proposals(self.world.model())
        asked = [p.subject for p in proposals if p.kind in (gm.P_PERSONAL, gm.P_NAMES) and p.certainty == gm.DOUBTFUL]
        self.assertEqual(asked, ["tenant.*persons"])  # one card for the whole table: what waits there blocks a grouping
        self.assertIn("tenant.*names", [p.subject for p in proposals])  # still one click away

    def test_a_whole_amount_with_the_name_and_the_facts_is_offered_with_a_click(self) -> None:
        entry = next(e for e in self._listed() if e["id"] == "tenant.rent_amount")
        self.assertIn(gm.OP_SUM, entry["click"])
        self._value(trc._plan("sum", "tenant.rent_amount"), "SELECT SUM(rent_amount) FROM tenant")  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
