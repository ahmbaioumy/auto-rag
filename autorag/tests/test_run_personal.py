"""run-layer L2b: a column about a person is found by the table and the kind of values, not only by a word in its name.

RED FIRST (what fails before): every column below whose name says nothing (other languages, abbreviations, no keys) is an
ordinary group. Invented data; six trades and counter examples. A wrongly protected column is allowed, a wrongly open one not.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import catalogue as cg
from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import person_evidence as pe
from autorag.engine import question_plan
from autorag.engine import value_store as vs
from autorag.engine.config import ConfigService
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_FIRST = ["Anna", "Bernd", "Clara", "Dirk", "Elif", "Farid", "Greta", "Hamza", "Ines", "Jonas", "Karim", "Lena", "Mona",
          "Nils", "Olga", "Pavel", "Rosa", "Sven", "Tara", "Uwe", "Vera", "Wim", "Xenia", "Yusuf", "Zoe", "Ali", "Bea",
          "Carl", "Dana", "Emil", "Fina", "Gero", "Hilde", "Igor", "Jana", "Kurt", "Lars", "Mira", "Nora", "Otto"]
_LAST = ["Ahrens", "Brandt", "Celik", "Dorn", "Engel", "Fuchs", "Graf", "Haas", "Iver", "Jung", "Kaya", "Lang", "Moser",
         "Nagel", "Otte", "Pohl", "Quast", "Roth", "Sommer", "Thiel", "Ulrich", "Vogt", "Weber", "Xander", "Yilmaz",
         "Zeller", "Adam", "Busch", "Conrad", "Decker", "Ebert", "Frank", "Gross", "Horn", "Imhof", "Jansen", "Kern",
         "Lorenz", "Mayer", "Neu"]
_FULL = [f"{f} {l}" for f, l in zip(_FIRST, _LAST)]
_MAIL = [f"{f.lower()}@example.org" for f in _FIRST]
_PHONE = [f"+49 30 55{i:05d}" for i in range(40)]
_TEXT = [f"Lives near the old harbour since {1990 + i % 20} and likes to sail on weekends with friends and family" for i in range(40)]
_BIRTH = [f"{1950 + i}-0{1 + i % 9}-1{i % 9}" for i in range(40)]
_CITY = [("Hamburg", "Berlin", "Bremen", "Kiel")[i % 4] for i in range(40)]
_OWN_CITY = [f"{l}dorf" for l in _LAST]
_HOSPITALS = [f"{w} Hospital" for w in ("Saint Mary", "General", "City", "North", "South", "Lakeside", "Hill", "River",
                                        "Central", "Harbour", "Park", "Forest")]
_GOODS = [f"Bolt M{i} x {10 + i}" for i in range(40)]
_SHOP_URLS = [f"Aisle {i % 9}, shelf {i}" for i in range(40)]


def _table(name: str, columns: dict[str, tuple[str, list[Any]]], key: str = "", comment: str | None = None):
    rows = max(len(v) for _, v in columns.values())
    cols = [discovery.ColumnInfo(name=c, type_name=kind, nullable=True, ordinal=i, distinct_count=len(set(map(str, v))),
                                 min_value=min(v) if kind == "DATE" else None, max_value=max(v) if kind == "DATE" else None)
            for i, (c, (kind, v)) in enumerate(columns.items())]
    info = discovery.TableInfo(schema_name="main", name=name, columns=cols, row_count=rows, comment=comment,
                               primary_key=(key,) if key else ())
    values = {("main", name, c): list(v) for c, (_, v) in columns.items()}
    return info, values


def _judge(*tables: Any, links: tuple = ()) -> dict[str, str]:
    infos = [t for t, _ in tables]
    values = {k: v for _, vs in tables for k, v in vs.items()}
    pe.judge(infos, values, links, ConfigService())
    return {f"{t.name}.{c.name}": c.person for t in infos for c in t.columns}


class TradesTest(unittest.TestCase):
    def assert_protected(self, found: dict[str, str], *columns: str) -> None:
        for column in columns:
            with self.subTest(column=column):
                self.assertTrue(found[column], "open, but about a person")

    def test_a_german_clinic_with_abbreviations_and_no_keys(self) -> None:
        found = _judge(_table("pat_stamm", {"vn": ("TEXT", _FIRST), "nn": ("TEXT", _LAST), "geb": ("DATE", _BIRTH),
                                            "wohnort": ("TEXT", _OWN_CITY), "bem": ("TEXT", _TEXT), "kk": ("TEXT", _CITY)}))
        self.assert_protected(found, "pat_stamm.vn", "pat_stamm.nn", "pat_stamm.geb", "pat_stamm.wohnort", "pat_stamm.bem",
                              "pat_stamm.kk")  # in a table of persons an unlisted word waits for the admin, however few the values

    def test_the_postcode_of_a_shop_stays_open_although_staff_point_at_it(self) -> None:
        shops = _table("shop", {"id": ("INTEGER", list(range(12))), "shop_name": ("TEXT", _HOSPITALS),
                                "postcode": ("TEXT", [f"8{i % 4:04d}" for i in range(12)])}, key="id")
        staff = _table("staff", {"nr": ("INTEGER", list(range(40))), "first_name": ("TEXT", _FIRST),
                                 "last_name": ("TEXT", _LAST), "shop_id": ("INTEGER", [i % 12 for i in range(40)])}, key="nr")
        found = _judge(shops, staff, links=((("main", "staff", "shop_id"), ("main", "shop", "id")),))
        self.assertEqual(found["shop.postcode"], "")
        self.assertFalse(gm.is_personal("postcode", gm.Settings.read(ConfigService()), "shop", False, True))

    def test_the_postcode_in_a_table_of_people_stays_protected(self) -> None:
        found = _judge(_table("customer", {"id": ("INTEGER", list(range(40))), "first_name": ("TEXT", _FIRST),
                                           "last_name": ("TEXT", _LAST),
                                           "postcode": ("TEXT", [f"8{i % 4:04d}" for i in range(40)])}, key="id"))
        self.assert_protected(found, "customer.postcode")

    def test_a_french_haulier_with_full_names_and_no_other_hint(self) -> None:
        found = _judge(_table("tbl_chf", {"code": ("INTEGER", list(range(40))), "lib": ("TEXT", _FULL)}, key="code"))
        self.assert_protected(found, "tbl_chf.lib")

    def test_a_title_is_a_name_part_only_when_few_short_and_repeating_beside_a_name_pair(self) -> None:
        found = _judge(_table("staff", {"anr": ("TEXT", [("Hr.", "Fr.", "Dr.")[i % 3] for i in range(40)]),
                                        "first_name": ("TEXT", _FIRST), "last_name": ("TEXT", _LAST),
                                        "job": ("TEXT", [("Senior Planner", "Fleet Driver")[i % 2] for i in range(40)]),
                                        "dep": ("TEXT", [("N1", "S2")[i % 2] for i in range(40)])}))
        self.assertTrue(found["staff.anr"])
        self.assertEqual((found["staff.job"], found["staff.dep"]), ("", ""))  # long, or not beside a pair

    def test_a_drivers_list_of_single_names(self) -> None:
        found = _judge(_table("faher", {"nr": ("INTEGER", list(range(40))), "ruf": ("TEXT", _FIRST)}, key="nr"))
        self.assert_protected(found, "faher.ruf")

    def test_a_school_with_contacts(self) -> None:
        found = _judge(_table("alu", {"apodo": ("TEXT", _FIRST), "correo": ("TEXT", _MAIL), "tfno": ("TEXT", _PHONE),
                                      "desc": ("TEXT", _TEXT)}))
        self.assert_protected(found, "alu.apodo", "alu.correo", "alu.tfno", "alu.desc")

    def test_a_hotel_extension_table_linked_one_to_one(self) -> None:
        guests = _table("gst", {"gid": ("INTEGER", list(range(40))), "em": ("TEXT", _MAIL), "nm": ("TEXT", _FULL)}, key="gid")
        extra = _table("gst_x", {"gid": ("INTEGER", list(range(40))), "pref": ("TEXT", _OWN_CITY),
                                 "pic": ("TEXT", [f"http://x.example/{i}.jpg" for i in range(40)])}, key="gid")
        found = _judge(guests, extra, links=((("main", "gst_x", "gid"), ("main", "gst", "gid")),))
        self.assert_protected(found, "gst.nm", "gst.em", "gst_x.pref", "gst_x.pic")

    def test_a_club_whose_database_says_it_in_a_comment(self) -> None:
        found = _judge(_table("mbr", {"k": ("INTEGER", list(range(40))), "z": ("TEXT", _OWN_CITY)}, key="k",
                              comment="one row per member of the club"))
        self.assert_protected(found, "mbr.z")

    def test_counter_examples_things_and_institutions_stay_open(self) -> None:
        found = _judge(_table("khs", {"id": ("INTEGER", list(range(12))), "haus": ("TEXT", _HOSPITALS)}, key="id"),
                       _table("art", {"id": ("INTEGER", list(range(40))), "bez": ("TEXT", _GOODS), "lagerplatz": ("TEXT", _SHOP_URLS),
                                      "gruppe": ("TEXT", [("Steel", "Brass")[i % 2] for i in range(40)])}, key="id"))
        for column, why in found.items():
            with self.subTest(column=column):
                self.assertEqual(why, "")


class OneRuleTest(unittest.TestCase):
    def test_what_the_evidence_says_is_personal_for_every_reader(self) -> None:
        from autorag.engine import generated_measures as gm

        info = discovery.ColumnInfo(name="vn", type_name="TEXT", nullable=True, ordinal=0, person="person_table")
        self.assertTrue(info.about_a_person)
        self.assertTrue(gm.is_personal("vn", gm.Settings.read(ConfigService()), "pat_stamm", info.about_a_person))

def _clinic(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE kartei (nr INTEGER PRIMARY KEY, vn TEXT, nn TEXT, geb DATE, ortsteil TEXT, station TEXT, "
                     "betrag REAL)")
        conn.executemany("INSERT INTO kartei VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(i, _FIRST[i], _LAST[i], _BIRTH[i], _OWN_CITY[i], ("Nord", "West")[i % 2], i + 0.5) for i in range(40)])
    return path


class _Clinic(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _clinic(self.root / "clinic.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class EveryWayToTheUserTest(unittest.TestCase):
    """A real scan and build: a column nobody named "name" reaches no list, choice, group, value store or sample."""

    def setUp(self) -> None:
        self.world = _Clinic(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.snapshot = self.world.build().snapshot

    def catalogue(self) -> Any:
        return self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001

    def test_no_value_and_no_choice_of_it_anywhere(self) -> None:
        table = self.snapshot.tables[0]
        secret = {"vn", "nn", "geb", "ortsteil"}
        for column in table.columns:
            if column.name in secret:
                with self.subTest(column=column.name):
                    self.assertTrue(column.person)
                    self.assertEqual((column.min_value, column.max_value), (None, None))
                    self.assertFalse([r for r in table.samples if column.name in r])
        catalogue = self.catalogue()
        listed = {e["id"] for e in cg.layer(catalogue, lambda t, c: True)}
        self.assertFalse(listed & {f"kartei.{c}" for c in secret})
        self.assertIn("kartei.nr", listed)
        self.assertFalse({d.column for d in catalogue.model.dimensions} & secret)
        self.assertEqual(catalogue.model.tables[0].time_column, None)
        said = json.dumps([listed, question_plan.list_text(cg.listing(catalogue, lambda t, c: True))], default=list)
        for word in (*_FIRST[:40], *_OWN_CITY):
            self.assertNotIn(word, said)
        values = self.world.store.gen_dir(self.world.store.active_generation()) / vs.VALUES_FILE
        stored = values.read_text(encoding="utf-8") if values.exists() else ""
        self.assertFalse([w for w in (*_FIRST, *_OWN_CITY) if f'"{w}"' in stored])

    def test_it_is_listed_and_the_admin_opens_it(self) -> None:
        card = next(p for p in gm.list_proposals(self.world.model()) if p.subject == "kartei.ortsteil")
        self.assertEqual((card.kind, card.certainty), (gm.P_PERSONAL, gm.CLEAR))  # L2c: protected is not asked
        self.assertIn("about a person", card.reason)
        gm.confirm_one(self.world.store, self.world.model(), card.subject, gm.USE, by="admin")
        self.assertIn("ortsteil", {d.column for d in self.catalogue().model.dimensions})

    def test_an_ai_may_only_raise_protection(self) -> None:
        kb.republish(self.world.store, self.world.store.active_generation(),
                     add_items=[kl.suggestion_item("kartei.station", personal=True)])
        self.assertNotIn("kartei.station", {e["id"] for e in cg.listing(self.catalogue(), lambda t, c: True)})


if __name__ == "__main__":
    unittest.main()
