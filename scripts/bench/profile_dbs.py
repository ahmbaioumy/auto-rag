import sqlite3, sys
from pathlib import Path
PERSON = ("email", "first_name", "last_name", "customer name", "url", "image", "avatar", "critic")
for db in sys.argv[1:]:
    c = sqlite3.connect(f"file:bench-sqlite/{db}.sqlite?mode=ro", uri=True)
    c.text_factory = lambda b: b.decode("utf-8", "replace")
    q = lambda s: c.execute(s).fetchall()
    print(f"===== {db}")
    for (t,) in q("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
        n = q(f'select count(*) from "{t}"')[0][0]
        print(f"TABLE {t} rows={n}")
        for col in q(f'pragma table_info("{t}")'):
            name, typ = col[1], col[2]
            k = f'"{name}"'
            nn, d, lo, hi = q(f'select count({k}), count(distinct {k}), min({k}), max({k}) from "{t}"')[0]
            line = f"  {name} {typ} nonnull={nn} distinct={d}"
            if not any(p in name.lower() for p in PERSON):
                line += f" min={str(lo)[:40]!r} max={str(hi)[:40]!r}"
                if d <= 1000 or any(w in name.lower() for w in ("name", "title", "city", "state")):
                    top = q(f'select {k}, count(*) from "{t}" group by 1 order by 2 desc, 1 limit {45 if d <= 45 else 14}')
                    line += " top=" + "; ".join(f"{str(v)[:45]}:{m}" for v, m in top)
            print(line)
    if db == "books":
        for s in ["select substr(order_date,1,4) y,count(*) from cust_order group by 1",
                  "select substr(publication_date,1,3)||'0s' y,count(*) from book group by 1",
                  "select s.status_value,count(*) from order_history h join order_status s using(status_id) group by 1",
                  "select count(*),count(distinct order_id) from order_line",
                  "select co.country_name,count(*) from cust_order o join address a on a.address_id=o.dest_address_id join country co using(country_id) group by 1 order by 2 desc limit 12",
                  "select p.publisher_name,count(*) from order_line l join book b using(book_id) join publisher p using(publisher_id) group by 1 order by 2 desc limit 8",
                  "select a.author_name,count(*) from book_author x join author a using(author_id) group by 1 order by 2 desc limit 12",
                  "select count(*),count(distinct title) from book",
                  "select method_name,cost from shipping_method"]:
            print("SQL", s, "->", q(s))
    if db == "superstore":
        u = " union all ".join(f'select * from {r}_superstore' for r in ("central", "east", "south", "west"))
        for s in [f'select substr("Order Date",1,4) y,count(*),count(distinct "Order ID"),round(sum(Sales),2),round(sum(Profit),2) from ({u}) group by 1',
                  f'select count(*),count(distinct "Order ID"),count(distinct "Customer ID"),count(distinct "Product ID") from ({u})',
                  'select count(*),count(distinct "Product ID"),count(distinct "Product Name") from product',
                  'select count(*),count(distinct "Customer ID") from people',
                  f'select Region,count(*) from ({u}) group by 1',
                  f'select count(*) from ({u}) s join product p on p."Product ID"=s."Product ID" and p.Region=s.Region']:
            print("SQL", s[:140], "->", q(s))
    if db == "movie_platform":
        for s in ["select substr(rating_timestamp_utc,1,4),count(*) from ratings group by 1",
                  "select count(*),count(distinct rating_id),count(distinct user_id),count(distinct movie_id) from ratings",
                  "select count(*),count(distinct user_id) from ratings_users", "select count(*),count(distinct user_id),count(distinct list_id) from lists_users",
                  "select substr(list_creation_timestamp_utc,1,4),count(*) from lists group by 1",
                  "select count(*),count(distinct movie_title),count(distinct director_name) from movies"]:
            print("SQL", s, "->", q(s))
