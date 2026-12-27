"""count31 probe: invented database, questions that want only a number. Prints what the app says for each."""
import random, sqlite3, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, ".")
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr, test_run_measures as trm, test_run_catalog as trc

F = "Aylin Boris Cato Dunja Eren Frauke Goran Heike Ilja Jutta Kenan Levke Marek Nadja Oskar Pia Quirin Ronja Stipe Tamme".split()
L = "Abel Bohm Cordes Dreyer Ewald Falk Greif Hinz Ihle Jahn Kolb Lutz Meinke Noack Oertel Plath Rahn Seidel Trost Urban".split()
STATES = ["Bavaria", "Hesse", "Saxony", "Bremen", "Berlin", "Hamburg"]
LAND = ["Germany", "France", "Austria", "Italy"]

def db(path):
    with sqlite3.connect(path) as c:
        c.executescript("""
        CREATE TABLE country_region(code TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE state_province(id INTEGER PRIMARY KEY, name TEXT, country_code TEXT REFERENCES country_region(code));
        CREATE TABLE address(id INTEGER PRIMARY KEY, address_line1 TEXT, city TEXT, state_province_id INTEGER REFERENCES state_province(id), postal_code TEXT);
        CREATE TABLE person(id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, email_address TEXT, phone_number TEXT,
            birth_date DATE, country TEXT, state TEXT, segment TEXT, status TEXT);
        CREATE TABLE person_address(person_id INTEGER REFERENCES person(id), address_id INTEGER REFERENCES address(id), PRIMARY KEY(person_id,address_id));
        CREATE TABLE supplier(id INTEGER PRIMARY KEY, company_name TEXT, contact_name TEXT, phone TEXT, country TEXT);
        """)
        for i, n in enumerate(LAND):
            c.execute("INSERT INTO country_region VALUES(?,?)", (n[:2].upper(), n))
        for i, n in enumerate(STATES):
            c.execute("INSERT INTO state_province VALUES(?,?,?)", (i+1, n, "GE"))
        for i in range(1, 301):
            c.execute("INSERT INTO address VALUES(?,?,?,?,?)", (i, f"{i} Long Road", f"Town{i%9}", i % 6 + 1, f"8{i:04d}"))
            f, l = F[i % 20], L[(i//20+i) % 20]
            c.execute("INSERT INTO person VALUES(?,?,?,?,?,?,?,?,?,?)", (i, f, l, f"{f}.{l}{i}@x.de", f"+49 151 {i:07d}",
                f"{1950+i%50}-0{1+i%9}-1{i%9}", LAND[i%4], STATES[i%6], ["retail","trade","public"][i%3], ["active","closed"][i%2]))
            c.execute("INSERT INTO person_address VALUES(?,?)", (i, i))
        for i in range(1, 61):
            c.execute("INSERT INTO supplier VALUES(?,?,?,?,?)", (i, f"Firm{i} Ltd", f"{F[i%20]} {L[(i*3)%20]}", f"+49 89 {i:06d}", LAND[i%4]))
    return path

QUESTIONS = [
 "how many people are there", "how many people live in Germany", "how many people are in Bavaria",
 "how many persons are in the state of Hesse", "how many people per segment", "number of people per country",
 "how many addresses are there", "how many addresses are in Bavaria", "how many addresses in the state of Saxony",
 "how many addresses per state", "how many email addresses are there", "how many suppliers are in France",
 "how many suppliers per country", "count of active people", "how many people have the status closed",
 "how many people in Germany by status",
]

class P(unittest.TestCase):
    def test_probe(self):
        w = trm._World(self); w.db = db(w.root / "p.sqlite"); w.svc = trm._service(w.db); w.cfg = w.svc.load(); w.hidden = ()
        auth = tr._auth(self); auth.grant_resource("analyst", [trm.SRC]); w.build()
        e = w.engine(auth)
        print("protected", e.catalogue_now().protected if hasattr(e.catalogue_now(), "protected") else None)
        for q in sys.argv_q:
            a = e.answer(q, "ann")
            print(f"- {q} -> {a.message_id or 'OK'} | {(a.text or a.message or '')[:120]!r} choices={[getattr(c,'text',c) for c in (a.choices or ())][:3]}")

# debug: COUNT31_DEBUG=1 prints what the word gate sees
import os
if os.environ.get("COUNT31_DEBUG"):
    from autorag.engine import plan_way as pw
    old = pw._personal
    def seen(q, entries, words):
        out = old(q, entries, words)
        print("GATE", q, out, sorted({x["table"] for x in entries if x["kind"] == gm.TABLE}))
        return out
    pw._personal = seen

if __name__ == "__main__":
    sys.argv_q = sys.argv[1:] or QUESTIONS
    tr.setUpModule()
    unittest.main(argv=["x"])

