"""person12: an address in a sheet (mail, phone, street) closes that column and never the sheet's products, categories and places.
Three invented sheets: a kiosk's sales, a repair shop's jobs, a club's parcel round."""

from __future__ import annotations

import datetime as dt
import unittest

from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService
from autorag.tests.test_run_model_close import _judge, _table

_N = 60
_DAYS = [(dt.date(2026, 3, 1) + dt.timedelta(days=i % 40)).isoformat() for i in range(_N)]


def _of(words: list[str]) -> tuple[str, list[str]]:
    return "TEXT", [words[i % len(words)] for i in range(_N)]


class AddressInTheSameSheetTest(unittest.TestCase):
    def check(self, sheet: str, address: tuple[str, list[str]], open_columns: dict[str, tuple[str, list[str]]]) -> None:
        number = f"{sheet.lower().rstrip('s')}_id"
        columns = {number: ("INTEGER", list(range(1, _N + 1))), "booked_on": ("DATE", _DAYS), **open_columns,
                   address[0]: ("TEXT", address[1]), "amount": ("INTEGER", [i % 7 + 1 for i in range(_N)])}
        found = _judge(_table(sheet, columns))
        settings = gm.Settings.read(ConfigService())
        hidden = {name: c.sensitive or gm.is_personal(c.name, settings, sheet, c.about_a_person, c.cleared)
                  for name in columns for c in (found[f"{sheet}.{name}"],)}
        self.assertEqual([], [name for name in (number, *open_columns) if hidden[name]])
        self.assertEqual([], [name for name in (address[0],) if not hidden[name]])

    def test_kiosk_sales_with_a_mail(self) -> None:
        self.check("Sales", ("customer_email", [f"c{i % 9}@example.invalid" for i in range(_N)]),
                   {"product": _of(["Apple", "Pear", "Carrot", "Potato", "Bread"]),
                    "category": _of(["Fruits", "Vegetables", "Bakery"]), "region": _of(["North", "South", "East", "West"])})

    def test_repair_jobs_with_a_phone(self) -> None:
        self.check("Repairs", ("client_phone", [f"+44 20 7946 0{i % 30:03d}" for i in range(_N)]),
                   {"item_name": _of(["Toaster", "Kettle", "Blender", "Radio"]), "brand": _of(["Norvik", "Palmer", "Quill"]),
                    "workshop_site": _of(["Harbour", "Station", "Old Mill"])})

    def test_parcels_with_a_street_address(self) -> None:
        self.check("Parcels", ("home_address", [f"{i} Elm Street" for i in range(_N)]),
                   {"parcel_type": _of(["Letter", "Box", "Tube"]), "depot_location": _of(["Riverside", "Hilltop", "Quayside"]),
                    "district": _of(["Ashby", "Corran", "Dunmore", "Elwick"])})


class PersonNamesThatRepeatTest(unittest.TestCase):
    """person13: a few names of persons, each in many rows (who did it), are personal: closed, the admin opens them. A
    column is one by what it is called (who does something) and by values that read like names; no list of names."""

    def check(self, sheet: str, persons: dict[str, list[str]], others: dict[str, list[str]], mail: bool) -> None:
        columns = {"booked_on": ("DATE", _DAYS), "amount": ("INTEGER", [i % 7 + 1 for i in range(_N)]),
                   **{n: _of(v) for n, v in {**persons, **others}.items()}}
        if mail:
            columns["customer_email"] = ("TEXT", [f"c{i % 9}@example.invalid" for i in range(_N)])
        found = _judge(_table(sheet, columns))
        settings = gm.Settings.read(ConfigService())
        hidden = {n: c.sensitive or gm.is_personal(c.name, settings, sheet, c.about_a_person, c.cleared)
                  for n in (*persons, *others) for c in (found[f"{sheet}.{n}"],)}
        self.assertEqual([], [n for n in persons if not hidden[n]])
        self.assertEqual([], [n for n in others if hidden[n]])

    def test_repair_jobs(self) -> None:
        self.check("Repairs", {"technician": ["Ana Petrov", "Luis Ortega", "Ben Okafor"], "checked_by": ["Ida", "Tom", "Mara"]},
                   {"product": ["Toaster Oven", "Stand Mixer", "Kettle"], "category": ["Small Kitchen", "Laundry Care"],
                    "workshop_site": ["Old Mill", "North Harbour"], "machine_name": ["Big Press", "Fine Lathe", "Hot Table"]}, True)

    def test_parcel_round_without_a_mail(self) -> None:
        self.check("Parcels", {"courier_name": ["Sam Hale", "Priya Nair", "Jon Marsh"], "driver": ["Kofi", "Lena", "Omar"]},
                   {"parcel_type": ["Small Box", "Long Tube"], "district": ["Ashby", "Corran", "Dunmore"],
                    "customer_segment": ["Small Business", "Private Home"], "courier_van": ["Blue Van", "Red Van"]}, False)

    def test_kiosk_sales(self) -> None:
        self.check("Sales", {"sales_rep": ["Nora Quist", "Emil Sand"], "account_manager": ["Rui Costa", "Aiko Mori"]},
                   {"item_name": ["Brown Bread", "Green Tea"], "region": ["North West", "South East"],
                    "contact_method": ["Phone", "Email", "Visit"], "agent_code": ["AX", "BQ"]}, True)


class FiguresAndTitlesOfAPersonsRecordTest(unittest.TestCase):
    """person14: a table of persons protects the persons, not every number in it: a figure or a title is no personal data by
    itself. Pay, health, birth and numbers that stand for a person stay closed."""

    def check(self, table: str, open_columns: dict, closed: dict, uncounted: bool = False) -> None:
        rows = range(_N)
        columns = {"first_name": ("TEXT", [f"{'ABCDEFGH'[i % 8]}{'klmnopqr'[i // 8]}ra" for i in rows]),
                   "surname": ("TEXT", [f"{'MNPRSTVW'[i // 8]}{'aeiouaei'[i % 8]}rk" for i in rows]),
                   "email": ("TEXT", [f"p{i}@example.invalid" for i in rows]), **open_columns, **closed}
        info, values = _table(table, columns)
        if uncounted:
            info.row_count = None
        found = _judge((info, values))
        settings = gm.Settings.read(ConfigService())
        hidden = {n: c.sensitive or gm.is_personal(c.name, settings, table, c.about_a_person, c.cleared)
                  for n in (*open_columns, *closed) for c in (found[f"{table}.{n}"],)}
        self.assertEqual([], [n for n in open_columns if hidden[n]])
        self.assertEqual([], [n for n in closed if not hidden[n]])

    def test_players_with_many_figures_in_a_table_nobody_counted(self) -> None:
        figure = lambda step: ("INTEGER", [30 + (i * step) % 41 for i in range(_N)])
        self.check("players", {"stamina": figure(3), "sliding_tackle": figure(7), "reflexes": figure(11)},
                   {"salary": figure(13), "blood_pressure": figure(17), "passport_number": ("INTEGER", list(range(900000, 900000 + _N)))},
                   uncounted=True)

    def test_employees_figures_and_titles(self) -> None:
        self.check("employees", {
            "years_served": ("INTEGER", [i % 23 for i in range(_N)]), "rating_avg": ("REAL", [i / 7 for i in range(_N)]),
            "title": _of([f"Sales Representative {chr(65 + i)}" for i in range(25)]),
            "title_of_courtesy": _of(["Mr.", "Ms.", "Dr."])},
            {"bonus": ("INTEGER", [i * 10 for i in range(_N)]), "heart_rate": ("INTEGER", [60 + i % 30 for i in range(_N)])})


if __name__ == "__main__":
    unittest.main()
