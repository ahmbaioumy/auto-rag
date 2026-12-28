"""count31: on six invented databases, what share of answerable questions waits for the admin's Yes, which kinds, and how many
Yes an admin would give. AI off, the Build as the app does it. Run from the product root: python scripts/count31/waits.py
Each question has its own SQL; after the recommended choices and after every Yes the answers are compared again."""
import os, random, re, sqlite3, sys, unittest
from collections import Counter

sys.path.insert(0, os.getcwd())
from autorag.engine import answer_model as am  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine import waiting_count  # noqa: E402
from autorag.tests import test_app3_rights as tr, test_run_measures as trm  # noqa: E402

R = random.Random(31)


def table(c, name, spec, rows, fk=""):
    c.execute(f"CREATE TABLE {name} ({', '.join(s for s in spec)}{', ' + fk if fk else ''})")
    c.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)


def day(i):
    return f"{2024 + i % 2}-{i % 12 + 1:02d}-{i % 27 + 1:02d}"


def clinic(c):  # declared keys
    table(c, "ward", ["id INTEGER PRIMARY KEY", "ward_name TEXT", "floor INTEGER"],
          [(i, f"Ward {'ABCDEFGH'[i - 1]}", i % 4) for i in range(1, 9)])
    table(c, "visit", ["id INTEGER PRIMARY KEY", "ward_id INTEGER REFERENCES ward(id)", "visit_date DATE", "urgency TEXT",
                       "fee REAL", "minutes INTEGER"],
          [(i, R.randint(1, 8), day(i), R.choice(["low", "medium", "high"]), round(R.uniform(20, 400), 2), R.randint(5, 90))
           for i in range(1, 601)])


CLINIC = [("how many visits are there", "SELECT COUNT(*) FROM visit"),
          ("how many visits per urgency", "SELECT urgency, COUNT(*) FROM visit GROUP BY 1"),
          ("total fee", "SELECT SUM(fee) FROM visit"), ("average minutes per visit", "SELECT AVG(minutes) FROM visit"),
          ("total fee by ward name", "SELECT w.ward_name, SUM(v.fee) FROM visit v JOIN ward w ON w.id = v.ward_id GROUP BY 1"),
          ("how many visits in Ward A", "SELECT COUNT(*) FROM visit v JOIN ward w ON w.id = v.ward_id WHERE w.ward_name = 'Ward A'"),
          ("largest fee", "SELECT MAX(fee) FROM visit"), ("how many wards are there", "SELECT COUNT(*) FROM ward"),
          ("total minutes in 2024", "SELECT SUM(minutes) FROM visit WHERE visit_date LIKE '2024%'"),
          ("average fee of high urgency visits", "SELECT AVG(fee) FROM visit WHERE urgency = 'high'")]


def shop(c):  # no declared keys, names that point
    table(c, "product", ["product_id INTEGER", "product_name TEXT", "category TEXT", "list_price REAL"],
          [(i, f"Item {i}", R.choice(["tools", "paint", "garden"]), round(R.uniform(2, 90), 2)) for i in range(1, 61)])
    table(c, "sale", ["sale_id INTEGER", "product_id INTEGER", "sale_date DATE", "quantity INTEGER", "amount REAL", "channel TEXT"],
          [(i, R.randint(1, 60), day(i), R.randint(1, 9), round(R.uniform(5, 500), 2), R.choice(["web", "counter"]))
           for i in range(1, 801)])


SHOP = [("how many sales are there", "SELECT COUNT(*) FROM sale"), ("total amount", "SELECT SUM(amount) FROM sale"),
        ("total quantity by channel", "SELECT channel, SUM(quantity) FROM sale GROUP BY 1"),
        ("total amount by category", "SELECT p.category, SUM(s.amount) FROM sale s JOIN product p USING (product_id) GROUP BY 1"),
        ("how many sales per category", "SELECT p.category, COUNT(*) FROM sale s JOIN product p USING (product_id) GROUP BY 1"),
        ("average list price", "SELECT AVG(list_price) FROM product"), ("how many products are there", "SELECT COUNT(*) FROM product"),
        ("how many sales for paint", "SELECT COUNT(*) FROM sale s JOIN product p USING (product_id) WHERE p.category = 'paint'"),
        ("total amount in 2025", "SELECT SUM(amount) FROM sale WHERE sale_date LIKE '2025%'"),
        ("highest amount", "SELECT MAX(amount) FROM sale")]


def school(c):
    table(c, "course", ["id INTEGER PRIMARY KEY", "title TEXT", "subject TEXT", "hours INTEGER"],
          [(i, f"Course {i}", R.choice(["math", "art", "music"]), R.randint(10, 60)) for i in range(1, 41)])
    table(c, "enrolment", ["id INTEGER PRIMARY KEY", "course_id INTEGER REFERENCES course(id)", "term TEXT", "grade_points REAL",
                           "tuition REAL", "enrolled_on DATE"],
          [(i, R.randint(1, 40), R.choice(["spring", "autumn"]), R.randint(1, 5), R.choice([200.0, 250.0, 300.0]), day(i))
           for i in range(1, 501)])


SCHOOL = [("how many courses are there", "SELECT COUNT(*) FROM course"),
          ("how many enrolments per term", "SELECT term, COUNT(*) FROM enrolment GROUP BY 1"),
          ("total tuition", "SELECT SUM(tuition) FROM enrolment"), ("average grade points", "SELECT AVG(grade_points) FROM enrolment"),
          ("total hours by subject", "SELECT subject, SUM(hours) FROM course GROUP BY 1"),
          ("how many enrolments for music", "SELECT COUNT(*) FROM enrolment e JOIN course c ON c.id = e.course_id WHERE c.subject = 'music'"),
          ("total tuition by subject", "SELECT c.subject, SUM(e.tuition) FROM enrolment e JOIN course c ON c.id = e.course_id GROUP BY 1"),
          ("longest course hours", "SELECT MAX(hours) FROM course"),
          ("how many enrolments in autumn", "SELECT COUNT(*) FROM enrolment WHERE term = 'autumn'"),
          ("total tuition in 2024", "SELECT SUM(tuition) FROM enrolment WHERE enrolled_on LIKE '2024%'")]


def stock(c):  # one flat table, as from a sheet
    table(c, "shipment", ["shipment_no TEXT", "depot TEXT", "carrier TEXT", "shipped_on DATE", "parcels INTEGER", "weight_kg REAL",
                          "freight_cost REAL", "state TEXT"],
          [(f"S{i:05d}", R.choice(["North", "South", "East"]), R.choice(["Roadline", "Seaway"]), day(i), R.randint(1, 30),
            round(R.uniform(1, 900), 1), round(R.uniform(10, 700), 2), R.choice(["delivered", "lost"])) for i in range(1, 701)])


STOCK = [("how many shipments are there", "SELECT COUNT(*) FROM shipment"), ("total parcels", "SELECT SUM(parcels) FROM shipment"),
         ("total freight cost by depot", "SELECT depot, SUM(freight_cost) FROM shipment GROUP BY 1"),
         ("average weight per shipment", "SELECT AVG(weight_kg) FROM shipment"),
         ("how many shipments per carrier", "SELECT carrier, COUNT(*) FROM shipment GROUP BY 1"),
         ("how many lost shipments", "SELECT COUNT(*) FROM shipment WHERE state = 'lost'"),
         ("total weight for Seaway", "SELECT SUM(weight_kg) FROM shipment WHERE carrier = 'Seaway'"),
         ("heaviest weight", "SELECT MAX(weight_kg) FROM shipment"),
         ("total parcels in 2025", "SELECT SUM(parcels) FROM shipment WHERE shipped_on LIKE '2025%'"),
         ("how many shipments in North", "SELECT COUNT(*) FROM shipment WHERE depot = 'North'")]


def library(c):  # no keys, other names on the two sides
    table(c, "branch", ["code TEXT", "branch_name TEXT", "district TEXT"],
          [(f"B{i}", f"{n} Branch", "Old" if i % 2 else "New") for i, n in enumerate(["Mill", "Oak", "Quay", "Hill", "Park", "Gate"])])
    table(c, "loan", ["loan_id INTEGER", "home TEXT", "lent_on DATE", "days_out INTEGER", "late_fee REAL", "media TEXT"],
          [(i, f"B{R.randint(0, 5)}", day(i), R.randint(1, 60), R.choice([0.0, 0.5, 1.5, 3.0]), R.choice(["book", "film"]))
           for i in range(1, 901)])


LIBRARY = [("how many loans are there", "SELECT COUNT(*) FROM loan"), ("total late fee", "SELECT SUM(late_fee) FROM loan"),
           ("average days out", "SELECT AVG(days_out) FROM loan"),
           ("how many loans per media", "SELECT media, COUNT(*) FROM loan GROUP BY 1"),
           ("how many loans per district", "SELECT b.district, COUNT(*) FROM loan l JOIN branch b ON b.code = l.home GROUP BY 1"),
           ("how many loans of Oak Branch", "SELECT COUNT(*) FROM loan l JOIN branch b ON b.code = l.home WHERE b.branch_name = 'Oak Branch'"),
           ("total late fee by media", "SELECT media, SUM(late_fee) FROM loan GROUP BY 1"),
           ("longest days out", "SELECT MAX(days_out) FROM loan"), ("how many branches are there", "SELECT COUNT(*) FROM branch"),
           ("total late fee in 2024", "SELECT SUM(late_fee) FROM loan WHERE lent_on LIKE '2024%'")]


def fleet(c):  # price and quantity: a product
    table(c, "vehicle", ["id INTEGER PRIMARY KEY", "plate TEXT", "model TEXT", "fuel TEXT"],
          [(i, f"PL-{i:04d}", R.choice(["Vanta", "Cargo", "Mini"]), R.choice(["diesel", "electric"])) for i in range(1, 51)])
    table(c, "refill", ["id INTEGER PRIMARY KEY", "vehicle_id INTEGER REFERENCES vehicle(id)", "filled_on DATE", "litres REAL",
                        "unit_price REAL", "station TEXT"],
          [(i, R.randint(1, 50), day(i), round(R.uniform(10, 80), 1), round(R.uniform(1.2, 2.1), 2),
            R.choice(["Ring Road", "Harbour"])) for i in range(1, 701)])


FLEET = [("how many vehicles are there", "SELECT COUNT(*) FROM vehicle"), ("total litres", "SELECT SUM(litres) FROM refill"),
         ("total litres by fuel", "SELECT v.fuel, SUM(r.litres) FROM refill r JOIN vehicle v ON v.id = r.vehicle_id GROUP BY 1"),
         ("average unit price", "SELECT AVG(unit_price) FROM refill"),
         ("how many refills per station", "SELECT station, COUNT(*) FROM refill GROUP BY 1"),
         ("how many refills of diesel vehicles", "SELECT COUNT(*) FROM refill r JOIN vehicle v ON v.id = r.vehicle_id WHERE v.fuel = 'diesel'"),
         ("total litres at Harbour", "SELECT SUM(litres) FROM refill WHERE station = 'Harbour'"),
         ("largest litres", "SELECT MAX(litres) FROM refill"), ("how many refills in 2025", "SELECT COUNT(*) FROM refill WHERE filled_on LIKE '2025%'"),
         ("how many vehicles per model", "SELECT model, COUNT(*) FROM vehicle GROUP BY 1")]

SIX = [("clinic", clinic, CLINIC), ("shop", shop, SHOP), ("school", school, SCHOOL), ("stock", stock, STOCK),
       ("library", library, LIBRARY), ("fleet", fleet, FLEET)]


def verdict(answer, truth):
    text = " ".join([answer.message or "", answer.admin_message or ""])
    numbers = [float(x) for x in re.findall(r"(?<![\w.-])\d+(?:\.\d+)?(?![\w.-])", (answer.text or "").replace(",", ""))]
    if answer.message_id or answer.choices or not numbers:
        waits = re.search(r"confirm|your admin|yes", text, re.I) is not None
        return "waits" if waits else "asked" if answer.choices else "refused"
    wanted = sorted(float(row[-1]) for row in truth)
    close = len(numbers) >= len(wanted) and all(any(abs(n - w) <= 0.011 * max(1, abs(w) / 100) for n in numbers) for w in wanted)
    return "right" if close else "WRONG"


class Waits(unittest.TestCase):
    def test_measure(self):
        total = Counter()
        for name, make, asked in SIX:
            w = trm._World(self)  # noqa: SLF001
            w.db = w.root / f"{name}.sqlite"
            with sqlite3.connect(w.db) as conn:
                make(conn)
            w.svc = trm._service(w.db); w.cfg = w.svc.load(); w.hidden = ()  # noqa: SLF001
            auth = tr._auth(self); auth.grant_resource("analyst", [trm.SRC]); w.build()  # noqa: SLF001

            def ask(stage):
                engine = w.engine(auth)
                with sqlite3.connect(w.db) as conn:
                    for question, query in asked:
                        answer = engine.answer(question, "ann")
                        found = verdict(answer, conn.execute(query).fetchall())
                        total[(stage, found)] += 1
                        if found != "right":
                            print(f"{stage} {name} {found}: {question} | {answer.message_id} {(answer.message or answer.text)[:110]!r}"
                                  f" {[c.label[:50] for c in answer.choices or ()][:3]}", flush=True)

            ask("fresh")
            build = w.model()
            cards = gm.list_proposals(build)
            clear = [p for p in cards if p.certainty == gm.CLEAR and p.proposal not in ("", gm.HIDDEN) and not p.decision]
            doubt = [p for p in cards if p.certainty != gm.CLEAR and not p.decision]
            links = [s for s in build.link_states if am.is_asked(s)]
            print(f"CARDS {name} clear={len(clear)} {Counter(p.kind for p in clear)} doubtful={len(doubt)} "
                  f"{Counter(p.kind for p in doubt)} links={[(s.child, s.parent, s.state, s.why, s.share) for s in links]} "
                  f"waiting_specs={len([s for s in build.generated if s.state == gm.WAITING])}", flush=True)
            gm.confirm_all_clear(w.store, build, by="admin", config_service=w.svc)
            am.accept_recommended(w.store, w.model, by="admin")
            print("PROVEN", name, [(x.child, x.child_column, x.parent) for x in w.model().link_states if x.proven], flush=True)
            store = w.store
            for f in (store.root,):
                (__import__("pathlib").Path(f) / waiting_count.FILE).unlink(missing_ok=True)
            ask("oneclick")
            asked_now = waiting_count.read(store)
            cards = {p.subject: p for p in gm.list_proposals(w.model())}
            behind = sorted(((waiting_count.of(asked_now, [s]), s) for s in cards), reverse=True)
            yes = 0
            for n, subject in behind:
                if not n:
                    break
                p = cards[subject]
                choice = next((c for c in (gm.SUM, gm.LAST, gm.AVG, gm.USE) if c in p.allowed), "")
                if not choice:
                    continue
                gm._save(store, [gm.decision(p.subject, choice, by="admin", table=p.table, column=p.column,
                                             column_type=p.column_type,
                                             time_column=p.date_columns[0] if len(p.date_columns) == 1 else "")],
                         None, w.svc, "confirm_one", "admin")
                yes += 1
                print("YES", name, subject, choice, n, flush=True)
            total[("admin", "yes")] += yes
            ask("after")
        print("TALLY", sorted(total.items()))


if __name__ == "__main__":
    tr.setUpModule()
    unittest.main(argv=["x"])
