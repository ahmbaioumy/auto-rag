"""count31: a question that wants only a number is no question for a personal detail.

A COUNT of rows may be asked of a table that is called by a word of a personal detail ("how many addresses are in ..."), and a
column that holds a GROUP of many persons (a country, a state, a segment, a status) groups and filters totals even when another
word of its name is a contact word. It never lists; a group of fewer persons than the setting stays hidden. Invented data."""

from __future__ import annotations

import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from autorag import app_main
from autorag.engine import answer_model as am
from autorag.engine import catalogue as cg
from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import person_evidence as pe
from autorag.engine import waiting_count
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.ui import links_view
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.tests import test_run_personal as trp

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_STATES = ["Bavaria", "Hesse", "Saxony", "Bremen", "Berlin", "Hamburg"]
_LANDS = ["Germany", "France", "Austria", "Italy"]
# count32: a word of ANY protected list keeps a column closed, whatever its last word says
_CLOSED = ("gender_status", "salary_status", "address_state", "address_country", "postal_state", "zip_country",
           "account_status", "user_segment", "birth_country", "email_status", "phone_status", "health_status_of_address",
           "shipping_address_state", "note_status", "name_region", "home_address", "postal_code", "address_line", "gender")


def _cycle(values: list[str], count: int) -> list[str]:
    return [values[i % len(values)] for i in range(count)]


def _word(number: int) -> str:
    return "N" + "".join(chr(97 + number // 26 ** place % 26) for place in range(3))


def _staff(count: int, *names: str) -> tuple[Any, dict[str, Any]]:
    """Persons whose names stand in columns of a language nobody listed, then the columns in question."""
    columns: dict[str, tuple[str, list[Any]]] = {
        "id": ("INTEGER", list(range(count))), "birth_date": ("DATE", _cycle(trp._BIRTH, count)),  # noqa: SLF001
        "vorname": ("TEXT", [_word(i) for i in range(count)]), "nachname": ("TEXT", [_word(i + 1000) for i in range(count)])}
    for name in names:
        columns[name] = ("TEXT", [_word(2000 + i % 37) for i in range(count)])
    table, values = trp._table("customer", columns, "id")  # noqa: SLF001
    pe.judge([table], values, (), ConfigService())
    settings = gm.Settings.read(ConfigService())
    return table, {c.name: (gm.is_personal(c.name, settings, "customer", c.about_a_person, c.cleared), c.crowd)
                   for c in table.columns}


class JudgeTest(unittest.TestCase):
    def test_a_group_of_many_persons_beside_the_names_is_counted(self) -> None:
        for name in ("region", "marital_status"):
            with self.subTest(column=name):
                self.assertEqual(_staff(200, name)[1][name], (False, True))

    def test_a_word_of_a_protected_list_keeps_the_column_closed(self) -> None:
        for name in _CLOSED:
            with self.subTest(column=name):
                self.assertTrue(_staff(200, name)[1][name][0])
        self.assertTrue(_staff(200, "region")[1]["nachname"][0])

    def test_a_protected_column_stays_closed_however_often_its_values_repeat(self) -> None:
        held = {"health_status": ("Diabetic", "Healthy"), "blood_group": ("A", "Zero"), "religion": ("Catholic", "Muslim"),
                "salary_band": ("low", "high"), "gender_status": ("female", "male"), "region": ("North", "South")}
        columns = {"id": ("INTEGER", list(range(200))), "birth_date": ("DATE", _cycle(trp._BIRTH, 200)),  # noqa: SLF001
                   "vorname": ("TEXT", [_word(i) for i in range(200)]), "nachname": ("TEXT", [_word(i + 1000) for i in range(200)]),
                   **{name: ("TEXT", _cycle(list(two), 200)) for name, two in held.items()},
                   "religion_id": ("INTEGER", _cycle([1, 2], 200))}
        table, values = trp._table("person", columns, "id")  # noqa: SLF001
        pe.judge([table], values, (), ConfigService())
        found = {c.name: c for c in table.columns}
        settings = gm.Settings.read(ConfigService())
        for name in (*held, "religion_id"):
            c = found[name]
            with self.subTest(column=name):
                self.assertEqual(gm.is_personal(name, settings, "person", c.about_a_person, c.cleared), name != "region")
                self.assertEqual(c.crowd, name == "region")

    def test_a_table_of_things_keeps_its_groups(self) -> None:
        for table_name, column in (("orders", "order_status"), ("product", "product_health")):
            with self.subTest(column=column):
                table, values = trp._table(table_name, {"id": ("INTEGER", list(range(200))),  # noqa: SLF001
                                                        column: ("TEXT", _cycle(["good", "poor"], 200))}, "id")
                pe.judge([table], values, (), ConfigService())
                c = table.columns[1]
                self.assertFalse(gm.is_personal(column, gm.Settings.read(ConfigService()), table_name,
                                                c.about_a_person, c.cleared))

    def test_a_table_that_only_links_to_a_person_keeps_health_and_pay_closed(self) -> None:
        def person(name: str) -> tuple[Any, dict[str, Any]]:
            return trp._table(name, {"id": ("INTEGER", list(range(200))),  # noqa: SLF001
                                     "birth_date": ("DATE", _cycle(trp._BIRTH, 200)),  # noqa: SLF001
                                     "vorname": ("TEXT", [_word(i) for i in range(200)]),
                                     "nachname": ("TEXT", [_word(i + 1000) for i in range(200)])}, "id")

        for table_name, pointer, target, closed, opened in (
                ("medical_record", "patient_id", "patient", ("diagnosis", "religion_id"), ()),
                ("absence", "employee_id", "employee", ("reason_illness", "disability_grade"), ()),
                ("orders", "customer_id", "customer", (), ("status", "payment_type"))):
            for declared in (True, False):
                columns = {"id": ("INTEGER", list(range(200))), pointer: ("INTEGER", _cycle(list(range(50)), 200)),
                           **{name: ("TEXT", _cycle(["first", "second"], 200)) for name in (*closed, *opened)}}
                table, values = trp._table(table_name, columns, "id")  # noqa: SLF001
                other, more = person(target)
                links = ((("main", table_name, pointer), ("main", target, "id")),) if declared else ()
                pe.judge([table, other], {**values, **more}, links, ConfigService())
                found = {c.name: c for c in table.columns}
                settings = gm.Settings.read(ConfigService())
                for name in (*closed, *opened):
                    c = found[name]
                    with self.subTest(table=table_name, column=name, declared=declared):
                        self.assertEqual(gm.is_personal(name, settings, table_name, c.about_a_person, c.cleared), name in closed)


class UnreadTargetTest(unittest.TestCase):
    """count35: a declared key counts although the admin left its target out of the scan. A real scan of an invented database."""

    def _open(self, child: str, target: str, parent: str, columns: tuple[str, ...]) -> set[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "unread.sqlite"
            with contextlib.closing(sqlite3.connect(path)) as conn, conn:
                if parent:
                    conn.execute(f"CREATE TABLE {target} ({parent})")
                conn.execute(f"CREATE TABLE {child} (id INTEGER PRIMARY KEY, emp_no INTEGER REFERENCES {target}(id), "
                             + ", ".join(f"{name} TEXT" for name in columns) + ")")
                conn.executemany(f"INSERT INTO {child} VALUES ({', '.join('?' * (2 + len(columns)))})",
                                 [(i, i % 40, *(("first", "second")[i % 2] for _ in columns)) for i in range(200)])
            svc = ConfigService()
            connect = lambda allowed: ReadOnlySqlConnector.for_sqlite(path, allowed_tables=list(allowed), config_service=svc)  # noqa: E731
            catalog = connect([])
            self.assertTrue(catalog.test_connection().ok)

            def data(allowed: Any) -> Any:
                found = connect(allowed)
                self.assertTrue(found.test_connection().ok)
                return found

            snap = discovery.scan(catalog, data_connector_factory=data, config_service=svc, config=svc.load(),
                                  selected_tables=[child], write_output=False)
            settings = gm.Settings.read(svc)
            return {c.name for t in snap.tables for c in t.columns if c.name in columns and not c.sensitive
                    and not gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)}

    def test_a_key_to_a_table_that_was_not_read(self) -> None:
        for child, target, parent, expected in (
                ("absence", "employee", "id INTEGER PRIMARY KEY", {"payment_type"}),        # a person by its name
                ("absence", "Employee", "id INTEGER PRIMARY KEY", {"payment_type"}),
                ("absence", "ma_stamm", "id INTEGER PRIMARY KEY, vn TEXT, birth_date DATE", {"payment_type"}),  # by its columns
                ("absence", "ma_stamm", "id INTEGER PRIMARY KEY", {"payment_type"}),        # nothing tells: closed
                ("absence", "ma_stamm", "", {"payment_type"}),                              # not there to be read
                ("absence", "product", "id INTEGER PRIMARY KEY, label TEXT", {"diagnosis", "payment_type"})):
            with self.subTest(target=target, told=parent):
                self.assertEqual(self._open(child, target, parent, ("diagnosis", "payment_type")), expected)


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.executescript("""
        CREATE TABLE region (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE address (id INTEGER PRIMARY KEY, address_line TEXT NOT NULL, region_id INTEGER NOT NULL REFERENCES region(id),
            postal_code TEXT NOT NULL);
        CREATE TABLE person (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
            email_address TEXT NOT NULL, country TEXT NOT NULL, segment TEXT NOT NULL);
        CREATE TABLE supplier (id INTEGER PRIMARY KEY, company_name TEXT NOT NULL, contact_name TEXT NOT NULL,
            country TEXT NOT NULL);
        """)
        conn.executemany("INSERT INTO region VALUES (?, ?)", list(enumerate(_STATES, 1)))
        for i in range(1, 301):
            first, last = trp._FIRST[i % 40], trp._LAST[(i // 40 + i) % 40]  # noqa: SLF001
            conn.execute("INSERT INTO address VALUES (?, ?, ?, ?)", (i, f"{i} Long Road", i % 6 + 1, f"8{i:04d}"))
            land = "Norway" if i in (7, 8) else _LANDS[i % 4]  # two persons only
            conn.execute("INSERT INTO person VALUES (?, ?, ?, ?, ?, ?)",
                         (i, first, last, f"{first}.{last}{i}@x.de".lower(), land, ("retail", "trade", "public")[i % 3]))
        conn.executemany("INSERT INTO supplier VALUES (?, ?, ?, ?)", [
            (i, f"Firm{i} Ltd", f"{trp._FIRST[i % 40]} {trp._LAST[(i * 3) % 40]}",  # noqa: SLF001
             "Norway" if i == 1 else _LANDS[i % 4]) for i in range(1, 61)])
    return path


class CountTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trm._World(self)  # noqa: SLF001
        self.world.db = _db(self.world.root / "count.sqlite")
        self.world.svc = trm._service(self.world.db)  # noqa: SLF001
        self.world.cfg = self.world.svc.load()
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.engine = self.world.engine(self.auth)

    def _truth(self, query: str) -> list[tuple[Any, ...]]:
        with sqlite3.connect(self.world.db) as conn:
            return conn.execute(query).fetchall()

    def test_how_many_of_a_table_called_by_a_personal_word(self) -> None:
        for question in ("how many addresses are in Bavaria", "number of addresses in Saxony", "count of addresses"):
            with self.subTest(question=question):
                answer = self.engine.answer(question, "ann")
                self.assertNotEqual(answer.message_id, "PLAN-SAY-PERSONAL", answer.message)
                self.assertNotEqual(answer.message_id, cg.PROTECTED)
        region = "Bavaria"
        result = self.engine.calculate(trc._plan("rows", "address",  # noqa: SLF001
                                                 filters=[{"column": "region.name", "value": region}]), "ann")
        self.assertEqual(int(result.rows[0][1]), self._truth(
            f"SELECT COUNT(*) FROM address a JOIN region r ON r.id = a.region_id WHERE r.name = '{region}'")[0][0])

    def test_a_personal_detail_stays_refused(self) -> None:
        for question in ("what is the address of Anna", "show the addresses in Bavaria", "list addresses",
                         "how many email addresses are there", "how many phone numbers are in Bavaria",
                         "how many people give their address in Bavaria", "how many addresses and phones are there"):
            with self.subTest(question=question):
                answer = self.engine.answer(question, "ann")
                self.assertTrue(answer.message_id, answer.text)

    def test_a_group_of_persons_is_counted_and_small_groups_are_not_shown(self) -> None:
        answer = self.engine.answer("how many people per country", "ann")
        self.assertIsNone(answer.message_id, answer.message)
        for land, count in self._truth("SELECT country, COUNT(*) FROM person GROUP BY 1 HAVING COUNT(*) >= 5"):
            self.assertIn(f"{land}: {count}", answer.text)
        self.assertNotIn("Norway", answer.text)
        few = self.engine.calculate(trc._plan("rows", "person",  # noqa: SLF001
                                              filters=[{"column": "person.country", "value": "Norway"}]), "ann")
        self.assertEqual(few.answer.message_id, "CAT-REFUSE-TOO-FEW")

    def test_suppliers_are_no_persons(self) -> None:
        answer = self.engine.answer("how many suppliers per country", "ann")
        self.assertIn("Norway: 1", answer.text)



def _shop(path: Path, *, orphan: bool = False, second: bool = False) -> Path:
    """No key is declared: a sale names its product by a column the parent table names the same way."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE product (product_id INTEGER, product_name TEXT, category TEXT)")
        conn.executemany("INSERT INTO product VALUES (?, ?, ?)",
                         [(i, f"Item {i}", ("tools", "paint", "garden")[i % 3]) for i in range(1, 61)])
        if second:
            conn.execute("CREATE TABLE products (product_id INTEGER, label TEXT)")
            conn.executemany("INSERT INTO products VALUES (?, ?)", [(i, f"Old {i}") for i in range(1, 61)])
        conn.execute("CREATE TABLE sale (sale_id INTEGER, product_id INTEGER, amount REAL)")
        conn.executemany("INSERT INTO sale VALUES (?, ?, ?)", [(i, (i * 7) % 60 + 1, i % 90 + 0.5) for i in range(1, 801)])
        if orphan:
            conn.execute("INSERT INTO sale VALUES (801, 999, 1.0)")
    return path


class ProvenLinkTest(unittest.TestCase):
    def _engine(self, **kwargs: Any) -> tuple[Any, Any, Any]:
        world = trm._World(self)  # noqa: SLF001
        world.db = _shop(world.root / "shop2.sqlite", **kwargs)
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg = world.svc.load()
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        self.auth = auth
        world.build()
        return world, world.engine(auth), [s for s in world.model().link_states if s.child_column == "product_id"]

    def test_a_link_the_data_proves_needs_no_yes(self) -> None:
        world, engine, states = self._engine()
        self.assertEqual([(s.proven, am.is_asked(s)) for s in states], [(True, False)])
        answer = engine.answer("how many sales per category", "ann")
        self.assertIsNone(answer.message_id, answer.message)
        with sqlite3.connect(world.db) as conn:
            for category, count in conn.execute("SELECT category, COUNT(*) FROM sale JOIN product USING (product_id) "
                                                "GROUP BY 1"):
                self.assertIn(f"{category}: {count}", answer.text)

    def test_a_link_with_one_exception_or_two_targets_is_not_proven(self) -> None:
        for kwargs in ({"orphan": True}, {"second": True}):
            with self.subTest(**kwargs):
                _, engine, states = self._engine(**kwargs)
                self.assertFalse([s for s in states if s.proven])
                answer = engine.answer("how many sales per category", "ann")
                self.assertIsNotNone(answer.message_id, answer.text)

    def test_running_numbers_under_a_name_that_does_not_name_the_target_need_a_yes(self) -> None:
        for column in ("item_ref", "product_no", "old_product_id"):
            with self.subTest(column=column):
                world = trm._World(self)  # noqa: SLF001
                world.db = _shop(world.root / "shop3.sqlite")
                with sqlite3.connect(world.db) as conn:
                    conn.execute(f"ALTER TABLE sale RENAME COLUMN product_id TO {column}")
                world.svc = trm._service(world.db)  # noqa: SLF001
                world.cfg = world.svc.load()
                world.hidden = ()
                world.build()
                self.assertFalse([s for s in world.model().link_states if s.proven])

    def test_a_proven_link_stands_under_its_own_heading_and_a_no_removes_it_at_once(self) -> None:
        world, engine, states = self._engine()
        admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
        data = admin.links()
        row = next(r for r in data["links"] if r["child_column"] == "product_id")
        self.assertTrue(row["proven"])
        self.assertFalse(row["listed"])
        html = links_view.links_section(data, lambda key, **values: key, "", 9)
        section = html.split("UI-LINKS-PROVEN", 1)[1].split("<h3>", 1)[0]
        item = section.split(f'data-reference="{row["reference"]}"', 1)[1].split("</li>", 1)[0]
        self.assertIn('value="reject"', item)
        self.assertNotIn('value="accept"', item)
        self.assertEqual(html.count(f'data-reference="{row["reference"]}"'), 1)
        self.assertEqual(admin.choose_link(row["reference"], am.REJECT, str(data["generation"])), "saved")
        self.assertIsNotNone(world.engine(self.auth).answer("how many sales per category", "ann").message_id)
        self.assertNotIn("UI-LINKS-PROVEN", links_view.links_section(admin.links(), lambda key, **values: key, "", 9))

    def test_a_sum_still_waits_and_the_questions_behind_it_are_counted(self) -> None:
        world, engine, _ = self._engine()
        for _ in range(2):
            self.assertEqual(engine.answer("total amount", "ann").message_id, "MSG-KNW-04")
        counts = waiting_count.read(world.store)
        self.assertEqual(waiting_count.of(counts, ["sale.amount"]), 2, counts)
        self.assertEqual(waiting_count.of(counts, ["sale.sale_id"]), 0)
        self.assertNotIn("total", " ".join(counts))


if __name__ == "__main__":
    unittest.main()
