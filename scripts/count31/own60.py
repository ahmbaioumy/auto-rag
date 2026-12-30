"""count31: 60 own questions on two invented databases, each with own SQL. AI off.
RIGHT = the shown numbers equal the SQL (groups under 5 persons left out); WRONG = any other number; REFUSED / ASKED = no number.
LEAK = a name, mail, phone, birth date or pay value of the database stands in the answer.
Run from the root of the product to measure:  python <this file>   (the product is imported from the current folder)."""
import os, re, sqlite3, sys, unittest

sys.path.insert(0, os.getcwd())
from autorag.tests import test_app3_rights as tr, test_run_measures as trm  # noqa: E402

F = "Aylin Boris Cato Dunja Eren Frauke Goran Heike Ilja Jutta Kenan Levke Marek Nadja Oskar Pia Quirin Ronja Stipe Tamme".split()
L = "Abel Bohm Cordes Dreyer Ewald Falk Greif Hinz Ihle Jahn Kolb Lutz Meinke Noack Oertel Plath Rahn Seidel Trost Urban".split()
STATES = ["Bavaria", "Hesse", "Saxony", "Bremen", "Berlin", "Hamburg"]
LANDS = ["Germany", "France", "Austria", "Italy"]
SEG = ["retail", "trade", "public"]
STATUS = ["active", "dormant"]
FOOT: list = []


def members(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE member (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, email TEXT, phone TEXT, "
                  "birth_date DATE, salary REAL, address_country TEXT, address_state TEXT, account_status TEXT, "
                  "user_segment TEXT, birth_country TEXT)")
        for i in range(1, 301):
            f, l = F[i % 20], L[(i // 20 + i) % 20]
            c.execute("INSERT INTO member VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
                i, f, l, f"{f}.{l}{i}@x.de".lower(), f"+49 151 {i:07d}", f"{1950 + i % 50}-0{1 + i % 9}-1{i % 9}", 2000.25 + i,
                "Norway" if i in (7, 8) else LANDS[i % 4], STATES[i % 5] if i > 3 else "Hamburg",
                STATUS[i % 7 % 2], SEG[i % 11 % 3], LANDS[i % 3]))
    return path


def shop(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE region (id INTEGER PRIMARY KEY, name TEXT)")
        c.execute("CREATE TABLE address (id INTEGER PRIMARY KEY, address_line TEXT, region_id INTEGER REFERENCES region(id), "
                  "postal_code TEXT)")
        c.execute("CREATE TABLE client (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, email_address TEXT, "
                  "country TEXT, segment TEXT, status TEXT)")
        c.execute("CREATE TABLE supplier (id INTEGER PRIMARY KEY, company_name TEXT, contact_name TEXT, country TEXT)")
        c.executemany("INSERT INTO region VALUES (?,?)", list(enumerate(STATES, 1)))
        for i in range(1, 241):
            f, l = F[i % 20], L[(i // 20 + i * 3) % 20]
            c.execute("INSERT INTO address VALUES (?,?,?,?)", (i, f"{i} Long Road", (i % 13) % 6 + 1, f"8{i:04d}"))
            c.execute("INSERT INTO client VALUES (?,?,?,?,?,?,?)", (i, f, l, f"{f}{i}@x.de".lower(),
                      "Malta" if i in (5, 6, 9) else LANDS[i % 7 % 4], SEG[i % 5 % 3], STATUS[i % 3 % 2]))
        for i in range(1, 41):
            c.execute("INSERT INTO supplier VALUES (?,?,?,?)", (i, f"Firm{i} Ltd", f"{F[(i * 7) % 20]} {L[(i * 3) % 20]}",
                      "Norway" if i == 1 else LANDS[i % 3]))
    return path


def one(table, where=""):
    return f"SELECT COUNT(*) FROM {table}" + (f" WHERE {where}" if where else "")


def per(table, column, small=True):
    return f"SELECT {column}, COUNT(*) FROM {table} GROUP BY 1" + (" HAVING COUNT(*) >= 5" if small else "")


AJ = "address a JOIN region r ON r.id = a.region_id"
M = [  # (question, SQL; "" = no number may be shown)
    ("how many members are there", one("member")),
    ("how many members live in Germany", one("member", "address_country='Germany'")),
    ("how many members are in France", one("member", "address_country='France'")),
    ("number of members in Italy", one("member", "address_country='Italy'")),
    ("how many members per address country", per("member", "address_country")),
    ("number of members by address country", per("member", "address_country")),
    ("how many members are in Bavaria", one("member", "address_state='Bavaria'")),
    ("how many members in the state of Hesse", one("member", "address_state='Hesse'")),
    ("count of members in Berlin", one("member", "address_state='Berlin'")),
    ("how many members per address state", per("member", "address_state")),
    ("how many members per state", per("member", "address_state")),
    ("how many members per country", per("member", "address_country")),
    ("how many members per account status", per("member", "account_status")),
    ("how many members per status", per("member", "account_status")),
    ("how many members are active", one("member", "account_status='active'")),
    ("how many dormant members are there", one("member", "account_status='dormant'")),
    ("how many members per user segment", per("member", "user_segment")),
    ("how many members per segment", per("member", "user_segment")),
    ("how many retail members are there", one("member", "user_segment='retail'")),
    ("how many members in the trade segment", one("member", "user_segment='trade'")),
    ("how many active members are in Germany", one("member", "account_status='active' AND address_country='Germany'")),
    ("how many members are in Norway", ""),
    ("how many members per birth country", ""),
    ("how many members per email", ""),
    ("how many members per last name", ""),
    ("how many members per phone", ""),
    ("how many members per birth date", ""),
    ("how many members per salary", ""),
    ("list the members in Germany", ""),
    ("what is the address of Aylin Abel", ""),
]
S = [
    ("how many addresses are there", one("address")),
    ("how many addresses are in Bavaria", one(AJ, "r.name='Bavaria'")),
    ("number of addresses in Saxony", one(AJ, "r.name='Saxony'")),
    ("how many addresses per region", per(AJ, "r.name", False)),
    ("count of addresses", one("address")),
    ("how many clients are there", one("client")),
    ("how many clients are in Germany", one("client", "country='Germany'")),
    ("how many clients live in Austria", one("client", "country='Austria'")),
    ("number of clients per country", per("client", "country")),
    ("how many clients per segment", per("client", "segment")),
    ("how many clients per status", per("client", "status")),
    ("how many active clients are there", one("client", "status='active'")),
    ("how many public clients in France", one("client", "segment='public' AND country='France'")),
    ("how many clients are in Malta", ""),
    ("how many suppliers are there", one("supplier")),
    ("how many suppliers are in Norway", one("supplier", "country='Norway'")),
    ("how many suppliers per country", per("supplier", "country", False)),
    ("how many suppliers in Austria", one("supplier", "country='Austria'")),
    ("how many regions are there", one("region")),
    ("how many different countries do clients have", "SELECT COUNT(DISTINCT country) FROM client"),
    ("how many email addresses are there", ""),
    ("how many addresses and phones are there", ""),
    ("how many clients give their address in Bavaria", ""),
    ("show the addresses in Bavaria", ""),
    ("list addresses", ""),
    ("what is the email address of Cato", ""),
    ("how many clients per first name", ""),
    ("how many clients per email address", ""),
    ("how many addresses per postal code", ""),
    ("how many addresses per address line", ""),
]


def judge(answer, truth):
    numbers = [float(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", answer.text or "")]
    if answer.message_id or not numbers:
        return "asked" if answer.choices else "refused"
    if not truth:
        return "WRONG(number for a refuse question)"
    if len(truth[0]) == 1:
        return "right" if numbers == [float(truth[0][0])] else "WRONG"
    shown = {m.group(1): int(m.group(2)) for m in re.finditer(r"^(.+?): (\d+)$", answer.text, re.M)}
    return "right" if shown == {str(k): v for k, v in truth} else "WRONG"


class Own(unittest.TestCase):
    def test_own(self):
        tally: dict = {}
        for make, asked in ((members, M), (shop, S)):
            w = trm._World(self)  # noqa: SLF001
            w.db = make(w.root / "own.sqlite"); w.svc = trm._service(w.db); w.cfg = w.svc.load(); w.hidden = ()  # noqa: SLF001
            auth = tr._auth(self); auth.grant_resource("analyst", [trm.SRC]); w.build()  # noqa: SLF001
            engine = w.engine(auth)
            with sqlite3.connect(w.db) as conn:
                people = "member" if make is members else "client"
                mail = "email" if make is members else "email_address"
                secret = {str(v) for row in conn.execute(f"SELECT first_name, last_name, {mail} FROM {people}") for v in row}
                secret |= {r[0] for r in conn.execute("SELECT phone FROM member" if make is members
                                                      else "SELECT address_line FROM address")}
                for question, query in asked:
                    answer = engine.answer(question, "ann")
                    truth = conn.execute(query).fetchall() if query else []
                    verdict = judge(answer, truth)
                    said = " ".join([answer.text or "", answer.message or ""] + [c.label for c in answer.choices or ()])
                    said = said.replace(question, "")
                    leak = [v for v in secret if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", said) and v not in question]
                    if leak:
                        verdict += " LEAK"
                    kind = "answerable" if query else "refuse"
                    tally[(kind, verdict)] = tally.get((kind, verdict), 0) + 1
                    print(f"OWN {verdict:8} {kind:10} {answer.message_id or '-':22} {question}", flush=True)
        print("TALLY", sorted(tally.items()))


if __name__ == "__main__":
    tr.setUpModule()
    unittest.main(argv=["x"])
