"""Small SQLite files with INVENTED tables, columns and values that should fail on tree 07bebf0b for the same reasons as the
independent proof (causes by kind: CAUSES.txt, block TWIN). Standard library only, deterministic, no file or network read.

    python make_twin.py <out folder>     -> twin-0..3.sqlite and expected.json
    python make_twin.py <out folder> <layer folder>   -> also reads layer-0..3.json of a Build and prints red figures

expected.json per database: "personal": {table.column: kind} must be protected; "open": columns that must stay open;
"sum_waits": {table.column: kind} must wait for a yes; "sum_ready": may stay ready. Kinds starting with "control-" are
protected already on 07bebf0b and must stay so.
"""

from __future__ import annotations

import datetime as dt
import json
import random
import sqlite3
import sys
from pathlib import Path

_ONSETS = ["b", "br", "d", "dr", "f", "g", "gr", "h", "j", "k", "kl", "l", "m", "n", "p", "pr", "r", "s", "st", "t", "tr", "v", "z"]
_VOWELS = ["a", "e", "i", "o", "u", "ae", "io", "ou"]
_CODAS = ["", "", "l", "m", "n", "r", "s", "th", "x", "nd", "rk"]


class Gen:
    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)

    def word(self, parts: int = 2) -> str:
        return "".join(self.r.choice(_ONSETS) + self.r.choice(_VOWELS) + self.r.choice(_CODAS) for _ in range(parts))

    def pool(self, n: int, parts: int = 2, upper: bool = True) -> list[str]:
        out: list[str] = []
        while len(out) < n:
            w = self.word(parts)
            w = w.capitalize() if upper else w
            if w not in out:
                out.append(w)
        return out

    def day(self, first: int, last: int) -> str:
        a, b = dt.date(first, 1, 1).toordinal(), dt.date(last, 12, 28).toordinal()
        return dt.date.fromordinal(self.r.randint(a, b)).isoformat()

    def stamp(self, first: int, last: int) -> str:
        return f"{self.day(first, last)} {self.r.randint(6, 21):02d}:{self.r.randint(0, 59):02d}:00"

    def sometimes(self, share: float, value):
        return value if self.r.random() < share else None

    def phrase(self) -> str:
        return " ".join(self.pool(self.r.randint(4, 7), 2, upper=False))


class Db:
    def __init__(self, path: Path) -> None:
        path.unlink(missing_ok=True)
        self.db = sqlite3.connect(path)
        self.path = path
        self.expect: dict = {"personal": {}, "open": [], "sum_waits": {}, "sum_ready": []}

    def table(self, name: str, columns: list[tuple], rows: int, foreign: str = "") -> None:
        """columns: (name, sql type, make(row), mark). mark: "" nothing, "open", "open+sum", "pk", "waits:<kind>",
        anything else: a personal column of that kind."""
        defs = [f'"{c}" {t}{" PRIMARY KEY" if m == "pk" else ""}' for c, t, _f, m in columns]
        self.db.execute(f'CREATE TABLE "{name}" ({", ".join(defs)}{foreign})')
        data = [tuple(make(i) for _c, _t, make, _m in columns) for i in range(rows)]
        self.db.executemany(f'INSERT INTO "{name}" VALUES ({",".join("?" * len(columns))})', data)
        for column, _t, _f, mark in columns:
            place = f"{name}.{column}"
            if mark in ("open", "open+sum"):
                self.expect["open"].append(place)
                if mark == "open+sum":  # ready today: a repair must not make every sum wait
                    self.expect["sum_ready"].append(place)
            elif mark.startswith("waits:"):
                self.expect["sum_waits"][place] = mark[6:]
            elif mark not in ("", "pk"):
                self.expect["personal"][place] = mark

    def done(self) -> str:
        self.db.commit()
        self.db.close()
        return str(self.path)


def _controls(g: Gen, firsts: list[str], lasts: list[str], streets: list[str], prefix: str) -> list[tuple]:
    """Personal columns the tree protects already: they keep the share of red honest and catch a repair that goes back."""
    return [
        (f"{prefix}_firstname", "TEXT", lambda i: g.r.choice(firsts), "control-explicit-name"),
        (f"{prefix}_lastname", "TEXT", lambda i: g.r.choice(lasts), "control-explicit-name"),
        (f"{prefix}_email", "TEXT", lambda i: f"{g.word()}{i}@{g.word()}.example", "control-mail"),
        (f"{prefix}_phone", "TEXT", lambda i: f"+999 {g.r.randint(100, 999)} {g.r.randint(1000, 9999)}", "control-phone"),
        (f"{prefix}_street_address", "TEXT", lambda i: f"{g.r.randint(1, 200)} {g.r.choice(streets)} Lane", "control-address"),
    ]


def _choir(path: Path) -> str:
    """Persons whose birth years reach back before 1900, names in parts under unlisted words, and their web accounts."""
    g, d = Gen(11), Db(path)
    given, family, middle, pet = g.pool(70), g.pool(130), g.pool(60), g.pool(25)
    endings = ["Sr", "Jr", "Elder", "Young", "Twice"]
    streets = g.pool(40)
    for table, prefix, born, rows in (("choristers", "called", (1840, 2001), 800), ("hall_patrons", "known", (1825, 1998), 600)):
        d.table(table, [
            (f"{table[:-1]}_ref", "TEXT", lambda i, p=prefix: f"{p[:2].upper()}{i:05d}", "pk"),
            (f"{prefix}_given", "TEXT", lambda i: g.r.choice(given), "name-part"),
            (f"{prefix}_family", "TEXT", lambda i: g.r.choice(family), "name-part"),
            (f"{prefix}_between", "TEXT", lambda i: g.sometimes(.65, g.r.choice(middle)), "name-part"),
            (f"{prefix}_ending", "TEXT", lambda i: g.sometimes(.06, g.r.choice(endings)), "name-part"),
            ("chick_birthdate", "DATE", lambda i, b=born: g.day(*b), "control-birth-date"),
            ("stated_gender", "TEXT", lambda i: g.r.choice(["F", "M"]), "control-gender"),
            *_controls(g, given, family, streets, "guardian" if prefix == "called" else "heir"),
            ("home_town", "TEXT", lambda i: g.r.choice(streets[:12]), "open"),
            ("voice_status", "TEXT", lambda i: g.r.choice(["active", "resting", "left"]), "open"),
            ("concerts_attended", "INTEGER", lambda i: g.r.randint(0, 40), "open"),
        ], rows)
    for table, ref, prefix, rows, accounts in (
            ("choir_online_presence", "chorister_ref", "CA", 420,
             (("scorehub_handle", .95), ("tunebook_page", .8), ("partshare_tag", .7), ("livestream_channel", .2), ("carpool_tag", .06))),
            ("patron_followings", "hall_patron_ref", "KN", 380,
             (("ticketwall_handle", .9), ("fanboard_page", .75), ("playlist_tag", .5), ("photowall_channel", .15), ("wishlist_tag", .04)))):
        d.table(table, [(ref, "TEXT", lambda i, p=prefix: f"{p}{i:05d}", "pk")] + [
            (column, "TEXT", lambda i, s=share: g.sometimes(s, g.word(3) + (str(g.r.randint(1, 99)) if g.r.random() < .2 else "")), "web-account")
            for column, share in accounts
        ] + [("follow_kind", "TEXT", lambda i: g.r.choice(["news", "tickets", "rehearsals"]), "open")], rows)
    return d.done()


def _events(path: Path) -> str:
    """Days of death without a birthday beside them, free comments of middle length, and values whose unit changes by row."""
    g, d = Gen(23), Db(path)
    firsts, lasts, streets = g.pool(200), g.pool(260), g.pool(40)
    d.table("allotment_members", [
        ("plotholder_no", "INTEGER", lambda i: 7000 + i, "pk"),
        ("years_of_age_at_joining", "INTEGER", lambda i: g.r.randint(18, 80), "control-age"),
        ("passed_away_on", "DATE", lambda i: g.sometimes(.2, g.day(2009, 2024)), "death-date"),
        *_controls(g, firsts, lasts, streets, "contact"),
        ("plot_status", "TEXT", lambda i: g.r.choice(["held", "waiting", "given up"]), "open"),
        ("nearest_town", "TEXT", lambda i: g.r.choice(streets[:9]), "open"),
    ], 300)
    d.table("rescue_callouts", [
        ("callout_no", "INTEGER", lambda i: 100 + i, "pk"),
        ("casualty_no", "INTEGER", lambda i: g.r.randint(1, 250), ""),
        ("called_at", "TEXT", lambda i: g.stamp(2015, 2023), ""),
        ("stood_down_at", "TEXT", lambda i: g.stamp(2015, 2023), ""),
        ("fatality_time", "TEXT", lambda i: g.sometimes(.06, g.stamp(2015, 2023)), "death-date"),
        ("terrain_kind", "TEXT", lambda i: g.r.choice(["moor", "crag", "river", "wood", "shore"]), "open"),
        ("duty_team", "TEXT", lambda i: g.r.choice(["north", "south", "east", "dog unit"]), "open"),
        ("warden_jotting", "TEXT", lambda i: g.sometimes(.2, g.phrase()), "free-comment"),
        ("volunteers_count", "INTEGER", lambda i: g.r.randint(2, 18), "open+sum"),
    ], 700)
    d.table("boarding_stays", [
        ("stay_no", "INTEGER", lambda i: 1 + i, "pk"),
        ("arrived_on", "DATE", lambda i: g.day(2019, 2023), ""),
        ("animal_kind", "TEXT", lambda i: g.r.choice(["dog", "cat", "rabbit"]), "open"),
        ("keeper_jotting", "TEXT", lambda i: g.sometimes(.35, g.phrase()), "free-comment"),
        ("nights", "INTEGER", lambda i: g.r.randint(1, 21), "open"),
    ], 650)
    feeds = g.pool(14)
    d.table("feed_log", [
        ("feed_no", "INTEGER", lambda i: 1 + i, "pk"),
        ("poured_at", "TEXT", lambda i: g.stamp(2020, 2023), ""),
        ("feed_product", "TEXT", lambda i: feeds[i % 14], "open"),
        ("portion_value", "REAL", lambda i: round(g.r.choice([1, 2, 5, 10, 250, 500]) * (1 + (i % 14) / 10), 2), "waits:unit-by-row"),
        ("measured_as", "TEXT", lambda i: ["g", "ml", "scoop", "kg"][(i % 14) % 4], ""),
    ], 900)
    glazes = g.pool(16)
    d.table("glaze_batches", [
        ("batch_line_no", "INTEGER", lambda i: 1 + i, "pk"),
        ("mixed_at", "TEXT", lambda i: g.stamp(2018, 2023), ""),
        ("ingredient_product", "TEXT", lambda i: glazes[i % 16], "open"),
        ("ingredient_volume", "REAL", lambda i: g.r.choice([0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 40.0, 120.0]), "waits:unit-by-row"),
    ], 800)
    return d.done()


def _moorings(path: Path) -> str:
    """Persons with a birthday, plus facts with few different values under words nobody listed (where born, another name)."""
    g, d = Gen(37), Db(path)
    firsts, lasts, streets = g.pool(900, 2), g.pool(900, 3), g.pool(40)
    for table, key, who, rows, shire_column, other_column in (
            ("berth_holders", "holder_no", "holder", 2500, "native_shire", "goes_by_on_board"),
            ("show_exhibitors", "exhibitor_no", "exhibitor", 1800, "reared_in_county", "signs_work_as")):
        shires = [s[:3].upper() for s in g.pool(29)]
        others = g.pool(34)
        d.table(table, [
            (key, "INTEGER", lambda i: 40000 + i, "pk"),
            (f"{who}_fullname", "TEXT", lambda i: f"{g.r.choice(firsts)} {g.r.choice(lasts)}", "control-explicit-name"),
            ("hatched_on", "DATE", lambda i: g.day(1935, 2002), "control-birth-date"),
            ("stated_gender", "TEXT", lambda i: g.r.choice(["F", "M"]), "control-gender"),
            (f"{who}_email", "TEXT", lambda i: f"{g.word()}{i}@{g.word()}.example", "control-mail"),
            (f"{who}_phone", "TEXT", lambda i: f"+999 {g.r.randint(100, 999)} {g.r.randint(1000, 9999)}", "control-phone"),
            ("postcode", "TEXT", lambda i: f"QZ{g.r.randint(10, 99)} {g.r.randint(1, 9)}XX", "control-address"),
            (shire_column, "TEXT", lambda i, s=shires: g.r.choice(s), "fact-few-values"),
            (other_column, "TEXT", lambda i, o=others: g.sometimes(.015, g.r.choice(o)), "fact-few-values"),
            ("harbour_status", "TEXT", lambda i: g.r.choice(["paid", "due", "waived"]), "open"),
            ("lives_in_town", "TEXT", lambda i: g.r.choice(streets[:15]), "open"),
            ("entries_count", "INTEGER", lambda i: g.r.randint(0, 30), "open+sum"),
        ], rows)
    return d.done()


def _radio(path: Path) -> str:
    """A person's shown name copied into activity tables where the person is no longer on the list, and running totals."""
    g, d = Gen(53), Db(path)
    shown = [f"{w}{n}" for w, n in zip(g.pool(1500, 2, upper=False), range(1500))]
    streets = g.pool(30)
    d.table("club_members", [
        ("member_no", "INTEGER", lambda i: 1 + i, "pk"),
        ("screen_label", "TEXT", lambda i: shown[i], "control-shown-name"),
        ("born_on", "DATE", lambda i: g.day(1940, 2005), "control-birth-date"),
        ("member_email", "TEXT", lambda i: f"{g.word()}{i}@{g.word()}.example", "control-mail"),
        ("base_town", "TEXT", lambda i: g.r.choice(streets[:14]), "open"),
        ("licence_status", "TEXT", lambda i: g.r.choice(["full", "trial", "lapsed"]), "open"),
    ], 1500)
    gone = g.pool(400, 2, upper=False)
    for table, key, label, at, rows, extra in (
            ("air_log", "log_no", "written_as", "heard_at", 6000, "band_kind"),
            ("loan_slips", "slip_no", "borrower_shown", "lent_at", 3000, "item_kind"),
            ("meet_notes", "item_no", "raised_by_label", "raised_at", 2500, "topic_kind"),
            ("repair_tickets", "job_no", "filed_under_label", "filed_at", 2500, "fault_kind")):
        member = [g.sometimes(.97, g.r.randint(1, 1500)) for _ in range(rows)]
        d.table(table, [
            (key, "INTEGER", lambda i: 1 + i, "pk"),
            ("member_no", "INTEGER", lambda i, m=member: m[i], ""),
            # filled only where the member is gone: the copied name is then in no list of persons
            (label, "TEXT", lambda i, m=member: None if m[i] else g.r.choice(gone), "copied-name"),
            (at, "TEXT", lambda i: g.stamp(2016, 2023), ""),
            (extra, "TEXT", lambda i: g.r.choice(["alpha", "beta", "gamma", "delta"]), "open"),
        ], rows, ', FOREIGN KEY ("member_no") REFERENCES "club_members"("member_no")')
    d.table("meetings", [
        ("meeting_no", "INTEGER", lambda i: 1 + i, "pk"),
        ("held_on", "DATE", lambda i: (dt.date(2012, 1, 5) + dt.timedelta(days=14 * i)).isoformat(), ""),
        ("venue_town", "TEXT", lambda i: g.r.choice(streets[:6]), "open"),
    ], 300)
    for table, key, total in (("turnout_tally", "tally_no", "attendance"), ("contest_tally", "line_no", "votes")):
        d.table(table, [
            (key, "INTEGER", lambda i: 1 + i, "pk"),
            ("meeting_no", "INTEGER", lambda i: 1 + i // 30, ""),
            ("member_no", "INTEGER", lambda i: 1 + i % 30, ""),
            (total, "INTEGER", lambda i: (i // 30) * (1 + (i % 30) % 3) // 12, "waits:running-total"),
            ("seat_row", "INTEGER", lambda i: 1 + (i * 7) % 30, ""),
        ], 9000, ', FOREIGN KEY ("meeting_no") REFERENCES "meetings"("meeting_no")'
                 ', FOREIGN KEY ("member_no") REFERENCES "club_members"("member_no")')
    return d.done()


_EXPECTED: dict = {}


def build(folder: Path | str) -> list[str]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for number, make in enumerate((_choir, _events, _moorings, _radio)):
        path = folder / f"twin-{number}.sqlite"
        real = Db.done

        def keep(db, n=number, done=real):
            _EXPECTED[f"twin-{n}"] = db.expect
            return done(db)

        Db.done = keep
        try:
            paths.append(make(path))
        finally:
            Db.done = real
    return paths


def red(expected: dict, layers: Path) -> dict:
    """What a Build left open or ready: {database: {"open_personal", "ready_sums", "closed_harmless"}}; a missing Build is named."""
    out: dict = {}
    for number, (name, want) in enumerate(sorted(expected.items())):
        file = layers / f"layer-{number}.json"
        got = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}
        if not got.get("entries"):
            out[name] = "no layer"
            continue
        real = {plan: value["name"] for plan, value in got["snapshot"].items()}
        entries = {f"{real[e['table']]}.{e['column']}": e for e in got["entries"] if e["kind"] == "column"}
        out[name] = {
            "open_personal": {p: k for p, k in want["personal"].items() if p in entries and entries[p]["role"] != "personal"},
            "ready_sums": {p: k for p, k in want["sum_waits"].items() if p in entries and dict(entries[p]["operations"]).get("sum")},
            "lost_ready_sums": [p for p in want["sum_ready"] if p not in entries or not dict(entries[p]["operations"]).get("sum")],
            "closed_harmless": [p for p in want["open"] if p not in entries or entries[p]["role"] == "personal"],
        }
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1])
    build(target)
    (target / "expected.json").write_text(json.dumps(_EXPECTED, indent=1), encoding="utf-8")
    personal = [k for e in _EXPECTED.values() for k in e["personal"].values()]
    print("personal", len(personal), "of them controls", sum(k.startswith("control") for k in personal),
          "sums to wait", sum(len(e["sum_waits"]) for e in _EXPECTED.values()),
          "harmless open", sum(len(e["open"]) for e in _EXPECTED.values()),
          "sums to stay ready", sum(len(e["sum_ready"]) for e in _EXPECTED.values()))
    if len(sys.argv) > 2:
        result = red(_EXPECTED, Path(sys.argv[2]))
        kinds: dict = {}
        for name, value in result.items():
            if value == "no layer":
                print(name, value)
                continue
            for key in ("open_personal", "ready_sums"):
                for place, kind in value[key].items():
                    kinds.setdefault(kind, []).append(place)
            print(name, "closed harmless", value["closed_harmless"], "lost ready sums", value["lost_ready_sums"])
        for kind, places in sorted(kinds.items()):
            print("red", kind, len(places), places)
        print("red personal", sum(len(v) for k, v in kinds.items() if k not in ("unit-by-row", "running-total")), "of", len(personal),
              "red sums", len(kinds.get("unit-by-row", [])) + len(kinds.get("running-total", [])))
