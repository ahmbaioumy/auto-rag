"""Fresh check set, two invented companies (30 questions). Written BEFORE the code was read.

build(folder) makes boatyard.db and tutoring.db (SQLite, deterministic); QUESTIONS holds
(id, company, question in a user's own words, expected SQL).
"""
import datetime as dt
import os
import random
import sqlite3

BOATYARD = """
CREATE TABLE mechanics (mechanic_id INTEGER PRIMARY KEY, mechanic_name TEXT NOT NULL, trade TEXT NOT NULL, hired_on DATE NOT NULL);
CREATE TABLE boats (boat_id INTEGER PRIMARY KEY, boat_name TEXT NOT NULL, hull_type TEXT NOT NULL, length_metres REAL NOT NULL, home_marina TEXT NOT NULL);
CREATE TABLE work_orders (order_id INTEGER PRIMARY KEY, boat_id INTEGER NOT NULL REFERENCES boats(boat_id), mechanic_id INTEGER NOT NULL REFERENCES mechanics(mechanic_id), opened_on DATE NOT NULL, closed_on DATE, job_kind TEXT NOT NULL, labour_hours REAL NOT NULL, labour_charge REAL NOT NULL, order_status TEXT NOT NULL);
CREATE TABLE parts_used (line_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES work_orders(order_id), part_name TEXT NOT NULL, quantity INTEGER NOT NULL, unit_price REAL NOT NULL);
"""

TUTORING = """
CREATE TABLE tutors (tutor_id INTEGER PRIMARY KEY, tutor_name TEXT NOT NULL, main_subject TEXT NOT NULL, hourly_pay REAL NOT NULL);
CREATE TABLE pupils (pupil_id INTEGER PRIMARY KEY, pupil_name TEXT NOT NULL, school_year INTEGER NOT NULL, district TEXT NOT NULL, joined_on DATE NOT NULL);
CREATE TABLE lessons (lesson_id INTEGER PRIMARY KEY, pupil_id INTEGER NOT NULL REFERENCES pupils(pupil_id), tutor_id INTEGER NOT NULL REFERENCES tutors(tutor_id), lesson_date DATE NOT NULL, subject TEXT NOT NULL, minutes INTEGER NOT NULL, fee REAL NOT NULL, delivery TEXT NOT NULL, attendance TEXT NOT NULL);
CREATE TABLE payments (payment_id INTEGER PRIMARY KEY, pupil_id INTEGER NOT NULL REFERENCES pupils(pupil_id), paid_on DATE NOT NULL, amount REAL NOT NULL, method TEXT NOT NULL);
"""


def _day(rng, first, span):
    return (first + dt.timedelta(days=rng.randrange(span))).isoformat()


def _boatyard(db):
    rng = random.Random(4711)
    db.executescript(BOATYARD)
    names = ["Ines Varga", "Tomas Rell", "Priya Sandoval", "Oskar Lind", "Noor Halabi", "Bram Teague"]
    trades = ["engine", "hull", "electrics", "rigging"]
    for i, name in enumerate(names, 1):
        db.execute("INSERT INTO mechanics VALUES (?,?,?,?)", (i, name, trades[i % 4], _day(rng, dt.date(2018, 1, 1), 2000)))
    marinas = ["Gull Point", "Sandbar Quay", "Elder Cove", "North Mole"]
    hulls = ["sailing yacht", "motor cruiser", "workboat", "dinghy"]
    for i in range(1, 61):
        db.execute("INSERT INTO boats VALUES (?,?,?,?,?)", (i, f"Vessel {i:03d}", rng.choice(hulls), round(rng.uniform(3.5, 18), 1), rng.choice(marinas)))
    parts = [("impeller", 38.0), ("anode", 17.5), ("bilge pump", 142.0), ("winch handle", 55.0), ("fuel filter", 12.0)]
    line = 0
    for i in range(1, 501):
        opened = dt.date(2025, 1, 1) + dt.timedelta(days=rng.randrange(690))
        status = rng.choices(["completed", "waiting for parts", "cancelled", "open"], [70, 10, 8, 12])[0]
        closed = (opened + dt.timedelta(days=rng.randrange(1, 40))).isoformat() if status == "completed" else None
        hours = round(rng.uniform(0.5, 30), 1)
        db.execute("INSERT INTO work_orders VALUES (?,?,?,?,?,?,?,?,?)", (i, rng.randrange(1, 61), rng.randrange(1, 7), opened.isoformat(), closed, rng.choice(["service", "repair", "refit", "inspection"]), hours, round(hours * rng.choice([48, 55, 62]), 2), status))
        for _ in range(rng.randrange(0, 4)):
            line += 1
            part, price = rng.choice(parts)
            db.execute("INSERT INTO parts_used VALUES (?,?,?,?,?)", (line, i, part, rng.randrange(1, 6), price))


def _tutoring(db):
    rng = random.Random(815)
    db.executescript(TUTORING)
    subjects = ["mathematics", "chemistry", "french", "history"]
    tutors = ["Dana Okafor", "Leif Moreau", "Sunita Bell", "Ruben Castell", "Mei Arden"]
    for i, name in enumerate(tutors, 1):
        db.execute("INSERT INTO tutors VALUES (?,?,?,?)", (i, name, subjects[i % 4], rng.choice([22.0, 25.0, 28.0, 31.0])))
    districts = ["Millbrook", "Hartfield", "Saltings", "Quarry Hill"]
    for i in range(1, 81):
        db.execute("INSERT INTO pupils VALUES (?,?,?,?,?)", (i, f"Pupil {i:03d}", rng.randrange(7, 14), rng.choice(districts), _day(rng, dt.date(2024, 9, 1), 700)))
    for i in range(1, 901):
        minutes = rng.choice([30, 45, 60, 90])
        db.execute("INSERT INTO lessons VALUES (?,?,?,?,?,?,?,?,?)", (i, rng.randrange(1, 76), rng.randrange(1, 6), _day(rng, dt.date(2025, 1, 1), 690), rng.choice(subjects), minutes, round(minutes * 0.7, 2), rng.choice(["online", "at centre", "home visit"]), rng.choices(["attended", "missed", "cancelled in time"], [80, 9, 11])[0]))
    for i in range(1, 351):
        db.execute("INSERT INTO payments VALUES (?,?,?,?,?)", (i, rng.randrange(1, 76), _day(rng, dt.date(2025, 1, 1), 690), float(rng.choice([42, 63, 84, 126, 168])), rng.choice(["card", "bank transfer", "cash"])))


def build(folder):
    paths = {}
    for company, fill in (("boatyard", _boatyard), ("tutoring", _tutoring)):
        path = os.path.join(folder, company + ".db")
        if os.path.exists(path):
            os.remove(path)
        db = sqlite3.connect(path)
        fill(db)
        db.commit()
        db.close()
        paths[company] = path
    return paths


Q = "SELECT {} FROM work_orders w"
QUESTIONS = [
    ("b01", "boatyard", "How many jobs did we open in March 2026?", "SELECT COUNT(*) FROM work_orders WHERE opened_on >= '2026-03-01' AND opened_on < '2026-04-01'"),
    ("b02", "boatyard", "What did we charge for labour altogether in 2025?", "SELECT SUM(labour_charge) FROM work_orders WHERE opened_on >= '2025-01-01' AND opened_on < '2026-01-01'"),
    ("b03", "boatyard", "How many jobs are stuck waiting for parts?", "SELECT COUNT(*) FROM work_orders WHERE order_status = 'waiting for parts'"),
    ("b04", "boatyard", "Average hours on a refit?", "SELECT AVG(labour_hours) FROM work_orders WHERE job_kind = 'refit'"),
    ("b05", "boatyard", "Which mechanic put in the most hours during 2026?", "SELECT m.mechanic_name FROM work_orders w JOIN mechanics m USING (mechanic_id) WHERE w.opened_on >= '2026-01-01' AND w.opened_on < '2027-01-01' GROUP BY m.mechanic_id ORDER BY SUM(w.labour_hours) DESC LIMIT 1"),
    ("b06", "boatyard", "Show me the number of jobs for each kind of job.", "SELECT job_kind, COUNT(*) FROM work_orders GROUP BY job_kind"),
    ("b07", "boatyard", "How many anodes have we fitted so far?", "SELECT SUM(quantity) FROM parts_used WHERE part_name = 'anode'"),
    ("b08", "boatyard", "What have the parts on repair jobs cost in total?", "SELECT SUM(p.quantity * p.unit_price) FROM parts_used p JOIN work_orders w USING (order_id) WHERE w.job_kind = 'repair'"),
    ("b09", "boatyard", "How many different boats came in during the second half of 2025?", "SELECT COUNT(DISTINCT boat_id) FROM work_orders WHERE opened_on >= '2025-07-01' AND opened_on < '2026-01-01'"),
    ("b10", "boatyard", "Jobs on motor cruisers from Gull Point, how many?", "SELECT COUNT(*) FROM work_orders w JOIN boats b USING (boat_id) WHERE b.hull_type = 'motor cruiser' AND b.home_marina = 'Gull Point'"),
    ("b11", "boatyard", "What's the longest boat we have on the books, in metres?", "SELECT MAX(length_metres) FROM boats"),
    ("b12", "boatyard", "Labour charge per marina for 2025, please.", "SELECT b.home_marina, SUM(w.labour_charge) FROM work_orders w JOIN boats b USING (boat_id) WHERE w.opened_on >= '2025-01-01' AND w.opened_on < '2026-01-01' GROUP BY b.home_marina"),
    ("b13", "boatyard", "How many inspections did Noor Halabi do?", "SELECT COUNT(*) FROM work_orders w JOIN mechanics m USING (mechanic_id) WHERE m.mechanic_name = 'Noor Halabi' AND w.job_kind = 'inspection'"),
    ("b14", "boatyard", "How many jobs that we finished took more than 20 hours?", "SELECT COUNT(*) FROM work_orders WHERE order_status = 'completed' AND labour_hours > 20"),
    ("b15", "boatyard", "How much labour did we bill on jobs that were not cancelled in January 2026?", "SELECT SUM(labour_charge) FROM work_orders WHERE order_status <> 'cancelled' AND opened_on >= '2026-01-01' AND opened_on < '2026-02-01'"),
    ("t01", "tutoring", "How many lessons were missed in 2025?", "SELECT COUNT(*) FROM lessons WHERE attendance = 'missed' AND lesson_date >= '2025-01-01' AND lesson_date < '2026-01-01'"),
    ("t02", "tutoring", "How much money came in during May 2026?", "SELECT SUM(amount) FROM payments WHERE paid_on >= '2026-05-01' AND paid_on < '2026-06-01'"),
    ("t03", "tutoring", "How many pupils did we teach online?", "SELECT COUNT(DISTINCT pupil_id) FROM lessons WHERE delivery = 'online'"),
    ("t04", "tutoring", "Total fees for chemistry lessons that were attended.", "SELECT SUM(fee) FROM lessons WHERE subject = 'chemistry' AND attendance = 'attended'"),
    ("t05", "tutoring", "Who is the best paid tutor per hour?", "SELECT tutor_name FROM tutors WHERE hourly_pay = (SELECT MAX(hourly_pay) FROM tutors)"),
    ("t06", "tutoring", "Lessons by subject for the first quarter of 2026.", "SELECT subject, COUNT(*) FROM lessons WHERE lesson_date >= '2026-01-01' AND lesson_date < '2026-04-01' GROUP BY subject"),
    ("t07", "tutoring", "What is the typical lesson length in minutes for French?", "SELECT AVG(minutes) FROM lessons WHERE subject = 'french'"),
    ("t08", "tutoring", "How many pupils live in Saltings?", "SELECT COUNT(*) FROM pupils WHERE district = 'Saltings'"),
    ("t09", "tutoring", "How much did people pay us in cash?", "SELECT SUM(amount) FROM payments WHERE method = 'cash'"),
    ("t10", "tutoring", "How many lessons has Sunita Bell given that the pupil actually turned up to?", "SELECT COUNT(*) FROM lessons l JOIN tutors t USING (tutor_id) WHERE t.tutor_name = 'Sunita Bell' AND l.attendance = 'attended'"),
    ("t11", "tutoring", "Which district brings us the most lesson fees?", "SELECT p.district FROM lessons l JOIN pupils p USING (pupil_id) GROUP BY p.district ORDER BY SUM(l.fee) DESC LIMIT 1"),
    ("t12", "tutoring", "How many new pupils joined us in 2025?", "SELECT COUNT(*) FROM pupils WHERE joined_on >= '2025-01-01' AND joined_on < '2026-01-01'"),
    ("t13", "tutoring", "Home visits for year 11 pupils: how many?", "SELECT COUNT(*) FROM lessons l JOIN pupils p USING (pupil_id) WHERE l.delivery = 'home visit' AND p.school_year = 11"),
    ("t14", "tutoring", "Number of lessons longer than an hour in June 2025", "SELECT COUNT(*) FROM lessons WHERE minutes > 60 AND lesson_date >= '2025-06-01' AND lesson_date < '2025-07-01'"),
    ("t15", "tutoring", "Average payment by bank transfer?", "SELECT AVG(amount) FROM payments WHERE method = 'bank transfer'"),
]

if __name__ == "__main__":
    import sys
    paths = build(sys.argv[1])
    for qid, company, _text, sql in QUESTIONS:
        db = sqlite3.connect(paths[company])
        print(qid, db.execute(sql).fetchall()[:6])
        db.close()
