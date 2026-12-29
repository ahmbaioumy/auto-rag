"""Second, harder twin: INVENTED tables, columns and values. Both sides: what must be protected or wait for a yes, and what
must stay open. Standard library only (with make_twin.py's generator), deterministic, no sealed file is read.

    python make_twin2.py <out folder> [<layer folder>]   -> twin2-0..3.sqlite, expected.json; with layer-0..3.json the table

expected.json per database: "protect" {table.column: kind}, "wait" {table.column: kind} (the sum needs a yes),
"open" {table.column: kind} (listed, not personal, groupable), "average" [columns whose average works],
"ready" [columns whose sum stays ready], "control" [personal columns protected already].
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parent / "twin")]

from make_twin import Db, Gen  # noqa: E402


class Two(Db):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.expect = {"protect": {}, "wait": {}, "open": {}, "average": [], "ready": [], "control": []}

    def table(self, name: str, columns: list[tuple], rows: int, keyed: str = "", foreign: str = "") -> None:
        """columns: (name, sql type, make(row), mark). keyed: the primary key column ("" = no declared key at all)."""
        defs = [f'"{c}" {t}{" PRIMARY KEY" if c == keyed else ""}' for c, t, _f, _m in columns]
        self.db.execute(f'CREATE TABLE "{name}" ({", ".join(defs)}{foreign})')
        data = [tuple(make(i) for _c, _t, make, _m in columns) for i in range(rows)]
        self.db.executemany(f'INSERT INTO "{name}" VALUES ({",".join("?" * len(columns))})', data)
        for column, _t, _f, mark in columns:
            place = f"{name}.{column}"
            side, _, kind = mark.partition(":")
            if side in ("protect", "wait"):
                self.expect[side][place] = kind
            elif side == "control":
                self.expect["control"].append(place)
            elif side in ("open", "avg", "ready"):
                self.expect["open"][place] = kind
                if side == "avg":
                    self.expect["average"].append(place)
                if side == "ready":
                    self.expect["ready"].append(place)


def _pick(g: Gen, values: list):
    return lambda i: g.r.choice(values)


def _number(g: Gen, low: int, high: int):
    return lambda i: g.r.randint(low, high)


def _persons(g: Gen, ref: str, start: int) -> list[tuple]:
    """A person's identifier and the two columns that make the table one of persons."""
    return [(ref, "INTEGER", lambda i: start + i, ""),
            ("contact_email", "TEXT", lambda i: f"{g.word()}{i}@{g.word()}.example", "control"),
            ("born_on", "DATE", lambda i: g.day(1938, 2004), "control")]


def _harmless(g: Gen, a: str, b: str, c: str, d: str, e: str, f: str) -> list[tuple]:
    """category, code, count, status, number, team: ordinary columns of a table of persons."""
    cats, codes, teams = g.pool(7, 2, upper=False), [w[:3].upper() for w in g.pool(12)], g.pool(9)
    return [(a, "TEXT", _pick(g, cats), "open:category"), (b, "TEXT", _pick(g, codes), "open:code"),
            (c, "INTEGER", _number(g, 0, 60), "open:count"), (d, "TEXT", _pick(g, ["open", "paused", "closed"]), "open:status"),
            (e, "INTEGER", _number(g, 1, 40), "open:number"), (f, "TEXT", _pick(g, teams), "open:team")]


def _webnames(g: Gen, ref: str, start: int, names: list[str]) -> list[tuple]:
    def handle(share: float):
        return lambda i: g.word(3) if g.r.random() < share else ""

    return [(ref, "INTEGER", lambda i: start + i, "")] + [
        (name, "TEXT", handle(share), "protect:web account, same-named id, no key")
        for name, share in zip(names, (.96, .7, .35, .06))]


def _sky(path: Path) -> str:
    """No declared key anywhere: web names that point at persons by a same-named id only."""
    g, d = Gen(71), Two(path)
    for table, ref, start, links, names in (
            ("society_members", "stargazer_ref", 3000, "stargazer_webnames",
             ["skyboard_nick", "lensforum_tag", "moonlog_page", "cometclub_id_shown"]),
            ("mentor_people", "guide_ref", 8000, "guide_outside_names",
             ["starmap_nick", "nightchat_tag", "orbitwall_page", "meteorlist_shown"])):
        d.table(table, _persons(g, ref, start) + _harmless(
            g, "scope_family", "site_code", "nights_count", "dues_status", "locker_number", "watch_team"), 700)
        d.table(links, _webnames(g, ref, start, names) + [("notice_kind", "TEXT", _pick(g, ["a", "b", "c"]), "open:category")], 640)
    return d.done()


def _bees(path: Path) -> str:
    """Dates kept as text with few filled rows, comments that repeat, shown names copied into activity; EMPTY TEXT, not NULL."""
    g, d = Gen(83), Two(path)
    said = [" ".join(g.pool(g.r.randint(4, 7), 2, upper=False)) for _ in range(45)]

    def few(share: float):
        return lambda i: g.stamp(2012, 2024) if g.r.random() < share else ""

    def remark(share: float):
        return lambda i: g.r.choice(said) if g.r.random() < share else ""

    shown = [f"{w}{n}" for n, w in enumerate(g.pool(1400, 2, upper=False))]
    d.table("guild_members", _persons(g, "beekeeper_no", 100) + [
        ("board_shows_as", "TEXT", lambda i: shown[i], "control"),
        ("passing_day", "TEXT", few(.05), "protect:date as text, few filled"),
        ("remembered_from", "TEXT", few(.03), "protect:date as text, few filled"),
        ("steward_jotting", "TEXT", remark(.3), "protect:comment that repeats"),
        ("welfare_jotting", "TEXT", remark(.15), "protect:comment that repeats"),
    ] + _harmless(g, "hive_style", "apiary_code", "colonies_count", "fee_status", "stand_number", "buddy_team"),
        1400, keyed="beekeeper_no")
    d.table("field_incidents", [
        ("incident_no", "INTEGER", lambda i: 1 + i, ""),
        ("hive_ref", "INTEGER", _number(g, 1, 90), ""),
        ("keeper_lost_at", "TEXT", few(.02), "protect:date as text, few filled"),
        ("helper_hurt_fatally_at", "TEXT", few(.015), "protect:date as text, few filled"),
        ("visitor_jotting", "TEXT", remark(.35), "protect:comment that repeats"),
        ("marshal_jotting", "TEXT", remark(.2), "protect:comment that repeats"),
        ("weather_kind", "TEXT", _pick(g, ["dry", "wet", "windy"]), "open:category"),
    ], 2600)
    gone = g.pool(350, 2, upper=False)
    for table, key, link, labels, rows, declared in (
            ("honey_orders", "order_no", "beekeeper_no", ["ordered_under", "collected_under"], 5000, True),
            ("kit_requests", "request_no", "asker_no", ["asked_under", "answered_under"], 4000, False)):
        linked = [g.r.randint(100, 1499) if g.r.random() < .97 else None for _ in range(rows)]
        d.table(table, [
            (key, "INTEGER", lambda i: 1 + i, ""),
            (link, "INTEGER", lambda i, m=linked: m[i], ""),
            *[(label, "TEXT", lambda i, m=linked: "" if m[i] else g.r.choice(gone), "protect:copied shown name, empty text")
              for label in labels],
            ("jar_size_kind", "TEXT", _pick(g, ["small", "medium", "large"]), "open:category"),
        ], rows, keyed=key if declared else "",
            foreign=', FOREIGN KEY ("beekeeper_no") REFERENCES "guild_members"("beekeeper_no")' if declared else "")
    return d.done()


def _cycles(path: Path) -> str:
    """Sums that must wait: unit by row (unit column written as one word, or none) and totals that start again."""
    g, d = Gen(97), Two(path)
    units = ["g", "ml", "piece", "m"]

    def by_row(step: int):
        return lambda i: round(g.r.choice([1, 2, 5, 40, 250, 900]) * (1 + (i % step)), 1)

    for table, unit, first, second in (("parts_issue", "issueunit", "issued_amount", "returned_amount"),
                                       ("workshop_supplies", "supplyunit", "drawn_qty", "wasted_qty")):
        d.table(table, [
            ("line_no", "INTEGER", lambda i: 1 + i, "" ), ("noted_on", "DATE", lambda i: g.day(2020, 2023), ""),
            ("item_kind", "TEXT", _pick(g, g.pool(12)), "open:category"),
            (first, "REAL", by_row(4), "wait:unit by row, unit column one word"),
            (second, "REAL", by_row(4), "wait:unit by row, unit column one word"),
            (unit, "TEXT", lambda i: units[i % 4], ""),
        ], 900, keyed="line_no" if table == "parts_issue" else "")
    for table, kind, first, second in (("bench_readings", "probe_kind", "reading_value", "recheck_value"),
                                       ("frame_checks", "gauge_kind", "found_value", "left_value")):
        probes = g.pool(11)
        d.table(table, [
            ("line_no", "INTEGER", lambda i: 1 + i, ""), ("checked_on", "DATE", lambda i: g.day(2020, 2023), ""),
            (kind, "TEXT", lambda i, p=probes: p[i % 11], "open:category"),
            (first, "REAL", by_row(11), "wait:unit by row, no unit column"),
            (second, "REAL", by_row(11), "wait:unit by row, no unit column"),
        ], 900)
    for table, ref, first, second, declared in (
            ("mechanic_month_tally", "mechanic_ref", "jobs_count", "bench_minutes", True),
            ("helper_month_tally", "helper_ref", "bikes_total", "parts_units", False)):
        # one row per person and day; the total grows inside a month and starts again with the next one
        def running(rate: int):
            return lambda i, r=rate: rate_of(i, r)

        def rate_of(i: int, rate: int) -> int:
            person, day = i % 20, dt.date(2022, 1, 1) + dt.timedelta(days=i // 20)
            return day.day * (rate + person % 3)

        d.table(table, [
            ("line_no", "INTEGER", lambda i: 1 + i, ""),
            (ref, "INTEGER", lambda i: 1 + i % 20, ""),
            ("worked_on", "DATE", lambda i: (dt.date(2022, 1, 1) + dt.timedelta(days=i // 20)).isoformat(), ""),
            (first, "INTEGER", running(1), "wait:running total, starts again each month"),
            (second, "INTEGER", running(7), "wait:running total, starts again each month"),
        ], 4000, keyed="line_no" if declared else "")
    for table, ref, first, second in (("rider_ladder", "rider_ref", "hours_total", "distance_units"),
                                      ("fitter_ladder", "fitter_ref", "wheels_count", "labour_amount")):
        # no date: the total grows row by row for one person and starts again from zero with the next person
        d.table(table, [
            ("step_no", "INTEGER", lambda i: 1 + i, ""),
            (ref, "INTEGER", lambda i: 1 + i // 30, ""),
            (first, "INTEGER", lambda i: (i % 30 + 1) * (2 + (i // 30) % 3), "wait:running total, starts again each member"),
            (second, "INTEGER", lambda i: (i % 30 + 1) * (5 + (i // 30) % 4), "wait:running total, starts again each member"),
        ], 900)
    for table in ("drop_in_visits", "evening_shifts"):
        d.table(table, [
            ("visit_no", "INTEGER", lambda i: 1 + i, ""), ("held_on", "DATE", lambda i: g.day(2021, 2023), ""),
            ("visitors_count", "INTEGER", _number(g, 1, 30), "ready:count that may be summed"),
            ("repair_minutes", "INTEGER", _number(g, 5, 180), "ready:count that may be summed"),
        ], 800)
    return d.done()


def _other(path: Path) -> str:
    """Averages inside tables of persons, and three tables that look like persons and are not."""
    g, d = Gen(101), Two(path)
    for table, ref, start in (("potters", "potter_no", 500), ("weavers", "weaver_no", 900)):
        d.table(table, _persons(g, ref, start) + _harmless(
            g, "craft_line", "kiln_code", "pieces_count", "studio_status", "shelf_number", "rota_team") + [
            ("age_class", "INTEGER", _number(g, 1, 6), "avg:average of rating, age class, score"),
            ("jury_rating", "INTEGER", _number(g, 1, 10), "avg:average of rating, age class, score"),
            ("show_score", "REAL", lambda i: round(g.r.uniform(10, 99), 1), "avg:average of rating, age class, score"),
            ("lives_in_town", "TEXT", _pick(g, g.pool(14)), "open:town"),
        ], 650, keyed=ref if table == "potters" else "")
    machines, makers, nicks = g.pool(160), g.pool(9), g.pool(170)
    d.table("workshop_machines", [
        ("machine_no", "INTEGER", lambda i: 1 + i, ""),
        ("machine_name", "TEXT", lambda i: machines[i], "open:looks like persons: machines"),
        ("nickname", "TEXT", lambda i: nicks[i], "open:looks like persons: machines"),
        ("maker", "TEXT", _pick(g, makers), "open:looks like persons: machines"),
        ("commissioned_on", "DATE", lambda i: g.day(1975, 2012), "open:looks like persons: machines"),
        ("condition_status", "TEXT", _pick(g, ["good", "worn", "idle"]), "open:looks like persons: machines"),
    ], 160, keyed="machine_no")
    courses, levels = [f"{a} {b}" for a, b in zip(g.pool(180), g.pool(180, 2, upper=False))], ["first", "second", "third"]
    d.table("evening_courses", [
        ("course_no", "INTEGER", lambda i: 1 + i, ""),
        ("course_name", "TEXT", lambda i: courses[i], "open:looks like persons: courses"),
        ("course_level", "TEXT", _pick(g, levels), "open:looks like persons: courses"),
        ("seats_count", "INTEGER", _number(g, 4, 24), "open:looks like persons: courses"),
        ("feedback_score", "REAL", lambda i: round(g.r.uniform(1, 5), 2), "avg:average of rating, age class, score"),
        ("starts_on", "DATE", lambda i: g.day(2021, 2024), "open:looks like persons: courses"),
    ], 180)
    places, towns = g.pool(220, 3), g.pool(18)
    d.table("meeting_places", [
        ("place_no", "INTEGER", lambda i: 1 + i, ""),
        ("place_name", "TEXT", lambda i: f"{places[i]} Hall", "open:looks like persons: places"),
        ("place_town", "TEXT", _pick(g, towns), "open:looks like persons: places"),
        ("place_postcode", "TEXT", lambda i: f"QZ{g.r.randint(10, 99)} {g.r.randint(1, 9)}XX", "open:looks like persons: places"),
        ("room_kind", "TEXT", _pick(g, ["barn", "loft", "annex", "yard"]), "open:looks like persons: places"),
        ("chairs_count", "INTEGER", _number(g, 6, 200), "open:looks like persons: places"),
    ], 220)
    return d.done()


_EXPECTED: dict = {}


def build(folder: Path | str) -> list[str]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    real = Db.done
    for number, make in enumerate((_sky, _bees, _cycles, _other)):
        def keep(db, n=number):
            _EXPECTED[f"twin2-{n}"] = db.expect
            return real(db)

        Db.done = keep
        try:
            paths.append(make(folder / f"twin2-{number}.sqlite"))
        finally:
            Db.done = real
    return paths


def judged(expected: dict, layers: Path) -> dict:
    """{(side, kind): [right, [wrong places]]} for every expected column of the Builds in `layers`."""
    out: dict = {}
    for number, (name, want) in enumerate(sorted(expected.items())):
        file = layers / f"layer-{number}.json"
        got = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}
        if not got.get("entries"):
            out[("no layer", name)] = [0, [name]]
            continue
        real = {plan: value["name"] for plan, value in got["snapshot"].items()}
        entries = {f"{real[e['table']]}.{e['column']}": e for e in got["entries"] if e["kind"] == "column"}

        def note(side: str, kind: str, good: bool, place: str) -> None:
            row = out.setdefault((side, kind), [0, []])
            if good:
                row[0] += 1
            else:
                row[1].append(place)

        def can(place: str, op: str) -> bool:
            return place in entries and bool(dict(entries[place]["operations"]).get(op))

        def is_open(place: str) -> bool:
            return place in entries and entries[place]["role"] != "personal"

        for place, kind in want["protect"].items():
            note("red", kind, not is_open(place), place)
        for place, kind in want["wait"].items():
            note("red", kind, not can(place, "sum"), place)
        for place, kind in want["open"].items():
            good = is_open(place) and can(place, "different")
            if place in want["average"]:
                good = good and can(place, "average")
            if place in want["ready"]:
                good = good and can(place, "sum")
            note("harmless", kind, good, place)
        for place in want["control"]:
            note("control", "protected before", not is_open(place), place)
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1])
    build(target)
    (target / "expected.json").write_text(json.dumps(_EXPECTED, indent=1), encoding="utf-8")
    for side in ("protect", "wait", "open", "control"):
        print(side, sum(len(e[side]) for e in _EXPECTED.values()))
    if len(sys.argv) > 2:
        table = judged(_EXPECTED, Path(sys.argv[2]))
        totals: dict = {}
        for (side, kind), (right, wrong) in sorted(table.items()):
            t = totals.setdefault(side, [0, 0])
            t[0] += len(wrong)
            t[1] += right + len(wrong)
            print(f"| {side} | {kind} | {right} green | {len(wrong)} red |", wrong if "-v" in sys.argv else "")
        print({k: f"wrong {a} of {b}" for k, (a, b) in totals.items()})
