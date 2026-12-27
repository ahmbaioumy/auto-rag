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


if __name__ == "__main__":
    unittest.main()
