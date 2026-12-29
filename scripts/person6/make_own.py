"""INVENTED database of a fencing hall (a subject no twin has). Standard library only, deterministic.
expected: protect {table.column: kind}, open {table.column: kind}, wait {table.column: kind} (the sum needs a yes)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent / "twin")]

from make_twin import Db, Gen  # noqa: E402


class Own(Db):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.expect = {"protect": {}, "open": {}, "wait": {}}

    def table(self, name: str, columns: list[tuple], rows: int, keyed: str = "") -> None:
        defs = [f'"{c}" {t}{" PRIMARY KEY" if c == keyed else ""}' for c, t, _f, _m in columns]
        self.db.execute(f'CREATE TABLE "{name}" ({", ".join(defs)})')
        data = [tuple(make(i) for _c, _t, make, _m in columns) for i in range(rows)]
        self.db.executemany(f'INSERT INTO "{name}" VALUES ({",".join("?" * len(columns))})', data)
        for column, _t, _f, mark in columns:
            side, _, kind = mark.partition(":")
            if side in self.expect:
                self.expect[side][f"{name}.{column}"] = kind


def build(folder: Path) -> tuple[str, dict]:
    g = Gen(211)
    folder.mkdir(parents=True, exist_ok=True)
    d = Own(folder / "fencing.sqlite")
    pick = lambda values: (lambda i: g.r.choice(values))  # noqa: E731
    some = lambda share, make: (lambda i: make(i) if g.r.random() < share else "")  # noqa: E731
    number = lambda a, b: (lambda i: g.r.randint(a, b))  # noqa: E731
    handle = lambda i: f"{g.word()}{g.r.choice(['_', '.', ''])}{g.r.randint(1, 99)}"  # noqa: E731

    def persons(ref: str, rows: int, ident):
        return [(ref, "INTEGER" if isinstance(ident(0), int) else "TEXT", ident, ""),
                ("contact_email", "TEXT", lambda i: f"{g.word()}{i}@{g.word()}.example", "protect:mail"),
                ("born_on", "DATE", lambda i: g.day(1945, 2012), "protect:birth")]

    harmless = lambda: [("blade_family", "TEXT", pick(["foil", "epee", "sabre"]), "open:category"),  # noqa: E731
                        ("home_town", "TEXT", pick(g.pool(16)), "open:town"),
                        ("kit_code", "TEXT", pick([w[:3].upper() for w in g.pool(40)]), "open:code"),
                        ("bouts_count", "INTEGER", number(0, 90), "open:count"),
                        ("fee_state", "TEXT", pick(["paid", "due", "waived"]), "open:status"),
                        ("piste_team", "TEXT", pick(g.pool(9)), "open:team")]
    # more persons than one look reads; the handles elsewhere carry no account word
    d.table("fencers", persons("fencer_ref", 6500, lambda i: 1000 + i) + harmless(), 6500, keyed="fencer_ref")
    d.table("fencer_elsewhere", [("fencer_ref", "INTEGER", lambda i: 7499 - i, "")] + [
        (name, "TEXT", some(share, handle), "protect:web handle, same-named id")
        for name, share in (("salleboard_shown", .95), ("duelspace_tag", .6), ("rankhub_page", .3), ("pistecast_id_shown", .07))
    ] + [("notice_kind", "TEXT", pick(["a", "b", "c"]), "open:category")], 900)
    # text identifiers, no key, stored with other capitals and blanks on the other side
    d.table("referees", persons("referee_tag", 300, lambda i: f"RF-{i:04d}") + [
        ("licence_grade", "TEXT", pick(["regional", "national", "world"]), "open:category")], 300)
    d.table("referee_outside", [("referee_tag", "TEXT", lambda i: f"rf-{i:04d} ", ""),
                                ("whistleforum_shown", "TEXT", some(.8, handle), "protect:web handle, text id"),
                                ("goes_by", "TEXT", some(.5, lambda i: g.word(2)), "protect:other name"),
                                ("card_colour", "TEXT", pick(["green", "amber", "red"]), "open:category")], 300)
    # no link by name at all: only the name and the form of the values say it
    shown = g.pool(700, 2, upper=False)
    d.table("hall_lockers", [("locker_no", "INTEGER", lambda i: 1 + i, ""),
                             ("key_holder_goes_as", "TEXT", lambda i: shown[i], "protect:handle without link"),
                             ("row_letter", "TEXT", pick(list("ABCDEFG")), "open:category"),
                             ("lock_serial", "TEXT", lambda i: f"LK{g.r.randint(100000, 999999)}", "open:serial number")],
            700, keyed="locker_no")
    weapons, halls = g.pool(220), g.pool(40, 2)
    d.table("weapons", [("weapon_no", "INTEGER", lambda i: 1 + i, ""),
                        ("model_title", "TEXT", lambda i: f"{weapons[i]} {g.r.randint(2, 9)}", "open:thing name"),
                        ("maker_mark", "TEXT", pick(g.pool(8)), "open:maker"),
                        ("grip_shape", "TEXT", pick(["french", "pistol", "belgian"]), "open:category"),
                        ("serial_stamp", "TEXT", lambda i: f"{g.word(1).upper()}-{g.r.randint(1000, 9999)}", "open:serial number"),
                        ("weight_grams", "INTEGER", number(300, 500), "open:number")], 220, keyed="weapon_no")
    d.table("salles", [("salle_no", "INTEGER", lambda i: 1 + i, ""),
                       ("salle_title", "TEXT", lambda i: f"{halls[i]} Salle", "open:thing name"),
                       ("floor_kind", "TEXT", pick(["wood", "metal", "rubber"]), "open:category"),
                       ("street_side", "TEXT", pick(["north", "south", "quay", "green"]), "open:category")], 40, keyed="salle_no")
    said = [" ".join(g.pool(g.r.randint(5, 8), 2, upper=False)) for _ in range(60)]
    d.table("bouts", [("bout_no", "INTEGER", lambda i: 1 + i, ""), ("fencer_ref", "INTEGER", number(1000, 1900), ""),
                      ("held_on", "DATE", lambda i: g.day(2020, 2024), "open:date"),
                      ("judge_aside", "TEXT", some(.3, lambda i: g.r.choice(said)), "protect:remark"),
                      ("bout_stage", "TEXT", pick(["pool", "direct", "final"]), "open:category"),
                      ("touches_given", "INTEGER", number(0, 15), "open:number")], 4000, keyed="bout_no")
    rounds = [(m, season, turn) for m in range(60) for season in (1, 2, 3, 4) for turn in range(1, 7)]
    d.table("season_running", [("fencer_ref", "INTEGER", lambda i: 1000 + rounds[i][0], ""),
                               ("season_no", "INTEGER", lambda i: rounds[i][1], ""),
                               ("round_no", "INTEGER", lambda i: rounds[i][2], ""),
                               ("touches_total", "INTEGER", lambda i: rounds[i][2] * (4 + rounds[i][0] % 3),
                                "wait:running total per season"),
                               ("points_so_far", "INTEGER", lambda i: sum(range(1, rounds[i][2] + 1)) + rounds[i][0] % 5,
                                "wait:running total per season")], len(rounds))
    d.db.commit()
    d.db.close()
    return str(d.path), d.expect
