"""refuse35: own new sentences on own small databases (none of them used in hunt2), rules only, every button pressed.

  python check.py <code root> <packages dir> <db,db> [cause,cause]
"""
import json
import random
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "bench"), str(ROOT / "scripts" / "catalog"),
                str(ROOT / "scripts" / "corecheck"), sys.argv[2]]
sys.dont_write_bytecode = True
import runner  # noqa: E402

FIRST = "Ana Bo Cem Dia Eli Fay Gus Hal Ida Jan Kim Lea Max Noa Ole Pia Quin Rex Sue Tom".split()
LAST = "Ahn Berg Cruz Diaz Egan Falk Gray Hart Ivy Jung Kuhn Lowe Mora Nash Oaks Penn Quist Rose Stein Toth".split()


def library(c: sqlite3.Connection) -> None:
    c.executescript("""
    CREATE TABLE books (book_id INTEGER PRIMARY KEY, title TEXT NOT NULL, genre TEXT NOT NULL, pages INTEGER NOT NULL,
        price REAL NOT NULL);
    CREATE TABLE members (member_id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
        birth_date DATE NOT NULL, billing_country TEXT NOT NULL, billing_city TEXT NOT NULL);
    CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, member_id INTEGER NOT NULL REFERENCES members(member_id),
        book_id INTEGER NOT NULL REFERENCES books(book_id), loan_date DATE NOT NULL, fee REAL NOT NULL);
    """)
    genres = ["Sci Fi & Fantasy", "Crime & Thriller", "History", "Poetry", "Children", "Travel Guides", "Cookery"]
    lands = ["Austria", "Australia", "Brazil", "Canada", "Denmark"]
    towns = ["Vienna", "Sydney", "São Paulo", "Montréal", "Aarhus"]
    r = random.Random(1)
    c.executemany("INSERT INTO books VALUES (?,?,?,?,?)", [(i, f"Book {i}", genres[i % 7], 90 + i * 7 % 500,
                                                             5 + i * 13 % 40) for i in range(1, 71)])
    c.executemany("INSERT INTO members VALUES (?,?,?,?,?,?)", [
        (i, FIRST[i % 20], LAST[(i * 3 + i // 20) % 20], f"19{50 + i % 45}-0{1 + i % 9}-1{i % 9}", lands[i * i % 5],
         f"Ville{chr(65 + i // 26)}{chr(97 + i % 26)}") for i in range(1, 121)])
    c.executemany("INSERT INTO loans VALUES (?,?,?,?,?)", [
        (i, 1 + r.randrange(120), 1 + r.randrange(70), f"{2023 + r.randrange(3)}-{1 + r.randrange(12):02d}-{1 + r.randrange(27):02d}",
         r.randrange(1, 30)) for i in range(1, 901)])


def bakery(c: sqlite3.Connection) -> None:
    c.executescript("""
    CREATE TABLE categories (category_id INTEGER PRIMARY KEY, category_name TEXT NOT NULL);
    CREATE TABLE products (product_id INTEGER PRIMARY KEY, product_name TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(category_id), unit_price REAL NOT NULL, units_in_stock INTEGER NOT NULL);
    CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, company_name TEXT NOT NULL, contact_name TEXT NOT NULL,
        contact_title TEXT NOT NULL, country TEXT NOT NULL, city TEXT NOT NULL);
    CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
        order_date DATE NOT NULL, ship_country TEXT NOT NULL, freight REAL NOT NULL);
    CREATE TABLE order_lines (line_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(order_id),
        product_id INTEGER NOT NULL REFERENCES products(product_id), unit_price REAL NOT NULL, quantity INTEGER NOT NULL);
    """)
    cats = ["Vegetables", "Breads & Rolls", "Cakes & Pastries", "Dairy Goods", "Spices", "Rice Cakes"]
    lands = ["Austria", "Australia", "Brazil", "Canada", "Denmark"]
    towns = ["Vienna", "Sydney", "São Paulo", "Montréal", "Aarhus"]
    titles = ["Owner", "Sales Manager", "Buyer", "Accountant"]
    r = random.Random(2)
    c.executemany("INSERT INTO categories VALUES (?,?)", list(enumerate(cats, 1)))
    c.executemany("INSERT INTO products VALUES (?,?,?,?,?)", [(i, f"Item {i}", 6 if i > 37 else 1 + i % 5, 2 + i * 7 % 30, i * 11 % 90)
                                                               for i in range(1, 41)])
    c.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", [
        (i, f"Shop {i} Ltd", f"{FIRST[i % 20]} {LAST[(i * 7 + i // 20) % 20]}", titles[i % 4], lands[(i + i // 7) % 5],
         towns[(i + i // 7) % 5]) for i in range(1, 101)])
    c.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", [
        (i, 1 + r.randrange(100), f"{2023 + r.randrange(3)}-{1 + r.randrange(12):02d}-{1 + r.randrange(27):02d}",
         lands[r.randrange(5)], r.randrange(5, 200)) for i in range(1, 501)])
    c.executemany("INSERT INTO order_lines VALUES (?,?,?,?,?)", [
        (i, 1 + r.randrange(500), 1 + r.randrange(40), r.randrange(2, 35), r.randrange(1, 20)) for i in range(1, 1501)])


def stall(c: sqlite3.Connection) -> None:
    c.executescript("""
    CREATE TABLE Sales (sale_id INTEGER PRIMARY KEY, sale_date DATE NOT NULL, product TEXT NOT NULL, quantity INTEGER NOT NULL,
        revenue REAL NOT NULL);
    CREATE TABLE Products (product TEXT PRIMARY KEY, category TEXT NOT NULL, unit_price REAL NOT NULL);
    """)
    r = random.Random(3)
    names = ["Mango", "Lime", "Fig", "Date", "Kiwi", "Plum", "Pear", "Yam"]
    c.executemany("INSERT INTO Products VALUES (?,?,?)", [(n, ["Fruit", "Root", "Dried"][i % 3], 2 + i) for i, n in enumerate(names)])
    c.executemany("INSERT INTO Sales VALUES (?,?,?,?,?)", [
        (i, f"{2024 + i % 2}-{1 + r.randrange(12):02d}-{1 + r.randrange(27):02d}", names[r.randrange(8)], r.randrange(1, 40),
         r.randrange(5, 500)) for i in range(1, 401)])


QS = json.loads((HERE / "sentences.json").read_text(encoding="utf-8"))
causes = set(sys.argv[4].split(",")) if len(sys.argv) > 4 else set()
data = Path(sys.argv[2]).parent / "tmp_refuse35"
data = HERE.parents[1] / "tmpw5" / f"r35db_{ROOT.name}"
data.mkdir(parents=True, exist_ok=True)


def flat(card: dict) -> str:
    return f"{card.get('message_id') or ''} {(card.get('message') or '')[:110]}".replace("\n", " ").strip()


for name in sys.argv[3].split(","):
    path = data / f"{name}.sqlite"
    if not path.exists():
        with sqlite3.connect(path) as conn:
            {"library": library, "bakery": bakery, "stall": stall}[name](conn)
    b = runner.Bench(path, {})
    for n, (ident, cause, question, truth) in enumerate(QS[name]):
        if causes and cause not in causes:
            continue
        got = runner.ask_one(b.engine, None, b.user, f"c{n}", question)
        card = got["card"]
        print(f"## {ident} {question}\n  {flat(card)}")
        for label, reply in zip(card["choices"] or [""], got["replies"]):
            print(f"  [{label}] -> {(reply.get('text') or flat(reply))[:170]}".replace("\n", " / "))
        if truth:
            with sqlite3.connect(path) as conn:
                print("  truth:", conn.execute(truth).fetchall()[:6])
    b.close()
