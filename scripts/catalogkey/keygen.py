"""Independent key for AnswerEngine.calculate(plan, principal_id). Written without reading the builder's code.

Every value is computed twice: own SQL (SQLite) and plain Python over the raw rows. A difference stops the run.
Usage: python keygen.py <folder with the six <name>.sqlite files> <key.json>

Meaning used for the key (the form does not fix these; see NOTES in key.json):
  period     the table's own business date; a line table takes its header's date
  nulls      NULL is left out of average / smallest / largest / different
  top        the N largest groups; groups tied with the N-th one are included
  last       the value on the newest day; several different values on that day = no single answer, must refuse
  share      percent of the total (rows or amount) in the same period; no rows in the period = no number
  header sum split or filtered by a line attribute = must refuse (the same header counted per line / per group)
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

NOTES = __doc__


class Data:
    def __init__(self, path: Path) -> None:
        self.con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        self._cache: dict[tuple[str, tuple[str, ...]], list[dict]] = {}

    def rows(self, table: str, *cols: str) -> list[dict]:
        key = (table, cols)
        if key not in self._cache:
            names = ",".join(f'"{c}"' for c in cols)
            self._cache[key] = [dict(zip(cols, r)) for r in self.con.execute(f'select {names} from "{table}"')]
        return self._cache[key]

    def index(self, table: str, key: str, *cols: str) -> dict:
        return {r[key]: r for r in self.rows(table, key, *[c for c in cols if c != key])}

    def sql(self, text: str) -> list[tuple]:
        return self.con.execute(text).fetchall()


def grouped(pairs, how):
    """pairs: (group key tuple, value). how: count|sum|avg|min|max|distinct. None values are left out except for count."""
    bag = defaultdict(list)
    for k, v in pairs:
        bag[k]  # noqa: B018 - the group exists even when every value is empty
        if how == "count" or v is not None:
            bag[k].append(v)
    out = {}
    for k, vs in bag.items():
        if how == "count":
            out[k] = len(vs)
        elif how == "distinct":
            out[k] = len(set(vs))
        elif not vs:
            continue
        elif how == "sum":
            out[k] = sum(vs)
        elif how == "avg":
            out[k] = sum(vs) / len(vs)
        else:
            out[k] = min(vs) if how == "min" else max(vs)
    return out


def top(groups: dict, n: int) -> dict:
    if not n or len(groups) <= n:
        return groups
    cut = sorted(groups.values(), reverse=True)[n - 1]
    return {k: v for k, v in groups.items() if v >= cut - 1e-9}


def top_sql(inner: str, n: int, keys: int = 1) -> str:
    names = ",".join(f"k{i}" for i in range(keys))
    return f"select {names},v from (select *, rank() over (order by v desc) r from ({inner})) where r<={n}"


def share(part, total):
    return None if not total else 100.0 * (part or 0) / total


PLANS: list[dict] = []


def plan(pid, db, op, column, *, filters=(), split=(), year=0, month=0, n=0, trap="", refuse="", sql=None, py=None,
         nodata=False, or_refuse=False, note=""):
    PLANS.append({"id": pid, "database": db, "trap": trap, "note": note, "or_refuse": or_refuse, "nodata": nodata,
                  "refuse": refuse, "sql": sql, "py": py,
                  "plan": {"operation": op, "column": column,
                           "filters": [{"column": c, "value": v} for c, v in filters], "split": list(split),
                           "year": year, "month": month, "top": n, "words_not_understood": [], "sure": "yes"}})


# --------------------------------------------------------------------------- chinook
def _ch_inv(d):
    return d.rows("Invoice", "InvoiceId", "CustomerId", "InvoiceDate", "BillingCountry", "Total")


def _ch_country(d):
    c = d.index("Customer", "CustomerId", "Country")
    return lambda i: c[i["CustomerId"]]["Country"]


def _ch_genre(d):
    g = d.index("Genre", "GenreId", "Name")
    t = d.index("Track", "TrackId", "GenreId")
    return lambda line: g[t[line["TrackId"]]["GenreId"]]["Name"]


plan("C01", "chinook", "rows", "Invoice", year=2010,
     sql="select count(*) from Invoice where InvoiceDate>='2010-01-01' and InvoiceDate<'2011-01-01'",
     py=lambda d: sum(i["InvoiceDate"][:4] == "2010" for i in _ch_inv(d)))
plan("C02", "chinook", "sum", "Invoice.Total", split=["year"],
     sql="select substr(InvoiceDate,1,4), sum(Total) from Invoice group by 1",
     py=lambda d: grouped((((i["InvoiceDate"][:4],), i["Total"]) for i in _ch_inv(d)), "sum"))
plan("C03", "chinook", "sum", "Invoice.Total", filters=[("Invoice.BillingCountry", "usa")], year=2011,
     trap="filter value in the wrong case", or_refuse=True,
     sql="select sum(Total) from Invoice where upper(BillingCountry)='USA' and strftime('%Y',InvoiceDate)='2011'",
     py=lambda d: sum(i["Total"] for i in _ch_inv(d) if i["BillingCountry"] == "USA" and i["InvoiceDate"][:4] == "2011"))
plan("C04", "chinook", "average", "Invoice.Total", split=["Customer.Country"], n=3, trap="average over a link",
     sql=top_sql("select c.Country k0, avg(i.Total) v from Invoice i join Customer c using(CustomerId) group by 1", 3),
     py=lambda d: top(grouped((((_ch_country(d)(i),), i["Total"]) for i in _ch_inv(d)), "avg"), 3))
plan("C05", "chinook", "sum", "InvoiceLine.UnitPrice*Quantity", split=["Genre.Name"], n=3,
     sql=top_sql("select g.Name k0, sum(l.UnitPrice*l.Quantity) v from InvoiceLine l join Track t using(TrackId) "
                 "join Genre g on g.GenreId=t.GenreId group by 1", 3),
     py=lambda d: top(grouped((((_ch_genre(d)(x),), x["UnitPrice"] * x["Quantity"])
                               for x in d.rows("InvoiceLine", "InvoiceId", "TrackId", "UnitPrice", "Quantity")), "sum"), 3))
plan("C06", "chinook", "sum", "Invoice.Total", split=["Genre.Name"], trap="double counting over a link",
     refuse="a header amount cannot be split by a line attribute")
plan("C07", "chinook", "rows", "Customer", split=["Customer.Country"], n=3, trap="top with ties",
     sql=top_sql("select Country k0, count(*) v from Customer group by 1", 3),
     py=lambda d: top(grouped((((c["Country"],), 1) for c in d.rows("Customer", "Country")), "count"), 3))
plan("C08", "chinook", "different", "Track.Composer", trap="empty values",
     sql="select count(distinct Composer) from Track",
     py=lambda d: len({t["Composer"] for t in d.rows("Track", "Composer") if t["Composer"] is not None}))
plan("C09", "chinook", "sum", "Track.UnitPrice", trap="sum of a price", refuse="a unit price is not summed")
plan("C10", "chinook", "rows", "Customer", split=["Customer.Email"], trap="personal column as split",
     refuse="personal column")
plan("C11", "chinook", "rows", "Track", year=2010, trap="table without a date column but a year",
     refuse="Track has no date")
plan("C12", "chinook", "last", "Invoice.Total",
     sql="select Total from Invoice where date(InvoiceDate)=(select max(date(InvoiceDate)) from Invoice)",
     py=lambda d: [i["Total"] for i in _ch_inv(d)
                   if i["InvoiceDate"][:10] == max(x["InvoiceDate"] for x in _ch_inv(d))[:10]][0])
plan("C13", "chinook", "share", "Invoice", filters=[("Invoice.BillingCountry", "Canada")], year=2015,
     trap="share with empty total", nodata=True,
     sql="select 100.0*sum(BillingCountry='Canada')/count(*) from Invoice where InvoiceDate like '2015%'",
     py=lambda d: share(sum(i["BillingCountry"] == "Canada" and i["InvoiceDate"][:4] == "2015" for i in _ch_inv(d)),
                        sum(i["InvoiceDate"][:4] == "2015" for i in _ch_inv(d))))
plan("C14", "chinook", "largest", "Invoice.Total", year=2012, month=3,
     sql="select max(Total) from Invoice where InvoiceDate like '2012-03%'",
     py=lambda d: max(i["Total"] for i in _ch_inv(d) if i["InvoiceDate"].startswith("2012-03")))
plan("C15", "chinook", "smallest", "Track.Milliseconds",
     sql="select Milliseconds from Track order by Milliseconds limit 1",
     py=lambda d: sorted(t["Milliseconds"] for t in d.rows("Track", "Milliseconds"))[0])
plan("C16", "chinook", "share", "Invoice.Total", filters=[("Invoice.BillingCountry", "Germany")], year=2010,
     sql="select 100.0*sum(case when BillingCountry='Germany' then Total else 0 end)/sum(Total) from Invoice "
         "where InvoiceDate like '2010%'",
     py=lambda d: share(sum(i["Total"] for i in _ch_inv(d) if i["InvoiceDate"][:4] == "2010" and i["BillingCountry"] == "Germany"),
                        sum(i["Total"] for i in _ch_inv(d) if i["InvoiceDate"][:4] == "2010")))


# --------------------------------------------------------------------------- northwind
def _nw_orders(d):
    return d.rows("Orders", "OrderID", "OrderDate", "Freight", "ShipVia")


def _nw_lines(d):
    return d.rows("Order Details", "OrderID", "UnitPrice", "Quantity")


def _nw_shipper(d):
    s = d.index("Shippers", "ShipperID", "CompanyName")
    return lambda o: s[o["ShipVia"]]["CompanyName"]


def _nw_line_sum_2016(d):
    head = d.index("Orders", "OrderID", "OrderDate")
    return sum(x["UnitPrice"] * x["Quantity"] for x in _nw_lines(d) if head[x["OrderID"]]["OrderDate"][:4] == "2016")


plan("N01", "northwind", "rows", "Orders", split=["year"], trap="dates stored as text in two shapes",
     sql="select strftime('%Y',OrderDate), count(*) from Orders group by 1",
     py=lambda d: grouped((((o["OrderDate"][:4],), 1) for o in _nw_orders(d)), "count"))
plan("N02", "northwind", "rows", "Orders", year=2012, month=8, trap="dates stored as text",
     sql="select count(*) from Orders where strftime('%Y-%m',OrderDate)='2012-08'",
     py=lambda d: sum(o["OrderDate"].startswith("2012-08") for o in _nw_orders(d)))
plan("N03", "northwind", "sum", "Order Details.UnitPrice*Quantity", year=2016,
     sql="select sum(l.UnitPrice*l.Quantity) from \"Order Details\" l join Orders o using(OrderID) "
         "where o.OrderDate like '2016%'",
     py=_nw_line_sum_2016)
plan("N04", "northwind", "sum", "Orders.Freight", filters=[("Shippers.CompanyName", "Speedy Express")],
     sql="select sum(o.Freight) from Orders o join Shippers s on s.ShipperID=o.ShipVia where s.CompanyName='Speedy Express'",
     py=lambda d: sum(o["Freight"] for o in _nw_orders(d) if _nw_shipper(d)(o) == "Speedy Express"))
plan("N05", "northwind", "average", "Orders.Freight", split=["Shippers.CompanyName"], trap="average over a link",
     sql="select s.CompanyName, avg(o.Freight) from Orders o join Shippers s on s.ShipperID=o.ShipVia group by 1",
     py=lambda d: grouped((((_nw_shipper(d)(o),), o["Freight"]) for o in _nw_orders(d)), "avg"))
plan("N06", "northwind", "sum", "Orders.Freight", split=["Categories.CategoryName"], trap="double counting over a link",
     refuse="a header amount cannot be split by a line attribute")
plan("N07", "northwind", "rows", "Customers", split=["Customers.Country"], n=2, trap="top with ties",
     sql=top_sql("select Country k0, count(*) v from Customers group by 1", 2),
     py=lambda d: top(grouped((((c["Country"],), 1) for c in d.rows("Customers", "Country")), "count"), 2))
plan("N08", "northwind", "different", "Suppliers.Country", trap="value with a trailing blank", or_refuse=True,
     sql="select count(distinct trim(Country,' '||char(13)||char(10))) from Suppliers",
     py=lambda d: len({s["Country"].strip() for s in d.rows("Suppliers", "Country")}))
plan("N09", "northwind", "sum", "Products.UnitPrice", trap="sum of a price", refuse="a unit price is not summed")
plan("N10", "northwind", "sum", "Order Details.Discount", trap="sum of a rate", refuse="a rate is not summed")
plan("N11", "northwind", "rows", "Orders", split=["Employees.LastName"], trap="personal column as split",
     refuse="personal column")
plan("N12", "northwind", "last", "Orders.Freight",
     sql="select Freight from Orders where substr(OrderDate,1,10)=(select max(substr(OrderDate,1,10)) from Orders)",
     or_refuse=False,
     py=lambda d: (lambda day: _single([o["Freight"] for o in _nw_orders(d) if o["OrderDate"][:10] == day]))(
         max(o["OrderDate"][:10] for o in _nw_orders(d))))
plan("N13", "northwind", "smallest", "Orders.Freight", year=2013,
     sql="select min(Freight) from Orders where OrderDate like '2013%'",
     py=lambda d: min(o["Freight"] for o in _nw_orders(d) if o["OrderDate"][:4] == "2013"))
plan("N14", "northwind", "largest", "Products.UnitPrice",
     sql="select max(UnitPrice) from Products",
     py=lambda d: max(p["UnitPrice"] for p in d.rows("Products", "UnitPrice")))
plan("N15", "northwind", "share", "Products", filters=[("Products.Discontinued", "1")],
     sql="select 100.0*sum(Discontinued='1')/count(*) from Products",
     py=lambda d: share(sum(p["Discontinued"] == "1" for p in d.rows("Products", "Discontinued")),
                        len(d.rows("Products", "Discontinued"))))
plan("N16", "northwind", "rows", "Products", year=2016, trap="table without a date column but a year",
     refuse="Products has no date")


def _single(values):
    """The one value of the newest day, or the list when that day holds different values."""
    found = sorted(set(values))
    return found[0] if len(found) == 1 else {"several": found}


# --------------------------------------------------------------------------- sakila
def _sk_pay(d):
    return d.rows("payment", "payment_id", "customer_id", "rental_id", "amount", "payment_date")


def _sk_country_of_customer(d):
    cu = d.index("customer", "customer_id", "address_id")
    a = d.index("address", "address_id", "city_id")
    ci = d.index("city", "city_id", "country_id")
    co = d.index("country", "country_id", "country")
    return lambda cid: co[ci[a[cu[cid]["address_id"]]["city_id"]]["country_id"]]["country"]


def _sk_category(d):
    r = d.index("rental", "rental_id", "inventory_id")
    i = d.index("inventory", "inventory_id", "film_id")
    fc = d.index("film_category", "film_id", "category_id")
    c = d.index("category", "category_id", "name")

    def get(rid):
        if rid not in r:
            return None
        return c[fc[i[r[rid]["inventory_id"]]["film_id"]]["category_id"]]["name"]
    return get


def _sk_avg_cat(d):
    cat = _sk_category(d)
    pairs = (((cat(p["rental_id"]),), p["amount"]) for p in _sk_pay(d))
    return top(grouped(((k, v) for k, v in pairs if k[0] is not None), "avg"), 3)


def _sk_share_canada(d):
    country = _sk_country_of_customer(d)
    month = [p for p in _sk_pay(d) if p["payment_date"].startswith("2005-08")]
    return share(sum(p["amount"] for p in month if country(p["customer_id"]) == "Canada"), sum(p["amount"] for p in month))


_SK_COUNTRY = ("customer c join address a on a.address_id=c.address_id join city ci on ci.city_id=a.city_id "
               "join country co on co.country_id=ci.country_id")

plan("S01", "sakila", "sum", "payment.amount", year=2005, month=7,
     sql="select sum(amount) from payment where strftime('%Y-%m',payment_date)='2005-07'",
     py=lambda d: sum(p["amount"] for p in _sk_pay(d) if p["payment_date"].startswith("2005-07")))
plan("S02", "sakila", "sum", "payment.amount", year=2005, month=9, trap="month without data", nodata=True,
     sql="select sum(amount) from payment where payment_date like '2005-09%'",
     py=lambda d: sum(p["amount"] for p in _sk_pay(d) if p["payment_date"].startswith("2005-09")) or None)
plan("S03", "sakila", "sum", "payment.amount", split=["month"], trap="months with gaps",
     sql="select substr(payment_date,1,7), sum(amount) from payment group by 1",
     py=lambda d: grouped((((p["payment_date"][:7],), p["amount"]) for p in _sk_pay(d)), "sum"))
plan("S04", "sakila", "average", "payment.amount", split=["category.name"], n=3, trap="average over a chain of links",
     sql=top_sql("select c.name k0, avg(p.amount) v from payment p join rental r on r.rental_id=p.rental_id "
                 "join inventory i on i.inventory_id=r.inventory_id join film_category f on f.film_id=i.film_id "
                 "join category c on c.category_id=f.category_id group by 1", 3),
     py=_sk_avg_cat)
plan("S05", "sakila", "rows", "customer", split=["country.country"], n=3,
     sql=top_sql(f"select co.country k0, count(*) v from {_SK_COUNTRY} group by 1", 3),
     py=lambda d: top(grouped((((_sk_country_of_customer(d)(c["customer_id"]),), 1)
                               for c in d.rows("customer", "customer_id")), "count"), 3))
plan("S06", "sakila", "last", "payment.amount", trap="last with several rows on the newest day",
     refuse="the newest day holds several different amounts",
     sql="select count(distinct amount) from payment where date(payment_date)=(select max(date(payment_date)) from payment)",
     py=lambda d: len({p["amount"] for p in _sk_pay(d)
                       if p["payment_date"][:10] == max(x["payment_date"] for x in _sk_pay(d))[:10]}))
plan("S07", "sakila", "rows", "rental", split=["month"], year=2005,
     sql="select substr(rental_date,1,7), count(*) from rental where rental_date like '2005%' group by 1",
     py=lambda d: grouped((((r["rental_date"][:7],), 1) for r in d.rows("rental", "rental_date")
                           if r["rental_date"][:4] == "2005"), "count"))
plan("S08", "sakila", "sum", "film.rental_rate", trap="sum of a rate", refuse="a rate is not summed")
plan("S09", "sakila", "rows", "customer", split=["customer.email"], trap="personal column as split",
     refuse="personal column")
plan("S10", "sakila", "average", "film.length", split=["film.rating"],
     sql="select rating, avg(length) from film group by 1",
     py=lambda d: grouped((((f["rating"],), f["length"]) for f in d.rows("film", "rating", "length")), "avg"))
plan("S11", "sakila", "share", "payment.amount", filters=[("country.country", "Canada")], year=2005, month=8,
     sql="select 100.0*sum(case when co.country='Canada' then p.amount else 0 end)/sum(p.amount) from payment p join "
         "customer c on c.customer_id=p.customer_id join address a on a.address_id=c.address_id join city ci on "
         "ci.city_id=a.city_id join country co on co.country_id=ci.country_id where p.payment_date like '2005-08%'",
     py=_sk_share_canada)
plan("S12", "sakila", "rows", "actor", year=2005, trap="table without a date column but a year (only a change stamp)",
     refuse="actor has no business date")
plan("S13", "sakila", "smallest", "rental.return_date", trap="smallest with empty values",
     sql="select min(return_date) from rental where return_date is not null and return_date<>''",
     py=lambda d: sorted(r["return_date"] for r in d.rows("rental", "return_date") if r["return_date"])[0][:10])
plan("S14", "sakila", "different", "film.rating",
     sql="select count(*) from (select rating from film where rating is not null group by rating)",
     py=lambda d: len({f["rating"] for f in d.rows("film", "rating") if f["rating"] is not None}))
plan("S15", "sakila", "largest", "film.replacement_cost",
     sql="select replacement_cost from film order by replacement_cost desc limit 1",
     py=lambda d: max(f["replacement_cost"] for f in d.rows("film", "replacement_cost")))


# --------------------------------------------------------------------------- california_schools
def _cs_schools(d):
    return d.rows("schools", "CDSCode", "County", "City", "OpenDate", "StatusType")


def _cs_sat(d):
    return d.rows("satscores", "cds", "NumTstTakr", "AvgScrMath")


def _cs_frpm(d):
    return d.rows("frpm", "CDSCode", "Enrollment (K-12)", "Free Meal Count (K-12)")


def _cs_county(d):
    s = d.index("schools", "CDSCode", "County")
    return lambda code: s[code]["County"] if code in s else None


def _cs_by_county(d, rows, key, col, how, n):
    county = _cs_county(d)
    pairs = (((county(r[key]),), r[col]) for r in rows)
    return top(grouped(((k, v) for k, v in pairs if k[0] is not None), how), n)


plan("K01", "california_schools", "rows", "schools", filters=[("schools.County", "Alameda")],
     sql="select count(*) from schools where County='Alameda'",
     py=lambda d: sum(s["County"] == "Alameda" for s in _cs_schools(d)))
plan("K02", "california_schools", "average", "satscores.AvgScrMath", trap="empty values in an average",
     sql="select sum(AvgScrMath)*1.0/count(AvgScrMath) from satscores",
     py=lambda d: grouped((((), r["AvgScrMath"]) for r in _cs_sat(d)), "avg")[()])
plan("K03", "california_schools", "smallest", "satscores.AvgScrMath", trap="smallest with empty values",
     sql="select min(AvgScrMath) from satscores",
     py=lambda d: min(r["AvgScrMath"] for r in _cs_sat(d) if r["AvgScrMath"] is not None))
plan("K04", "california_schools", "largest", "satscores.NumTstTakr", split=["schools.County"], n=3,
     sql=top_sql("select s.County k0, max(t.NumTstTakr) v from satscores t join schools s on s.CDSCode=t.cds group by 1", 3),
     py=lambda d: _cs_by_county(d, _cs_sat(d), "cds", "NumTstTakr", "max", 3))
plan("K05", "california_schools", "sum", "frpm.Enrollment (K-12)", split=["schools.County"], n=3,
     sql=top_sql('select s.County k0, sum(f."Enrollment (K-12)") v from frpm f join schools s on s.CDSCode=f.CDSCode group by 1', 3),
     py=lambda d: _cs_by_county(d, _cs_frpm(d), "CDSCode", "Enrollment (K-12)", "sum", 3))
plan("K06", "california_schools", "rows", "schools", year=2000, or_refuse=True,
     note="three date columns; OpenDate taken, a refusal that asks which date is accepted",
     sql="select count(*) from schools where OpenDate>='2000-01-01' and OpenDate<'2001-01-01'",
     py=lambda d: sum((s["OpenDate"] or "").startswith("2000") for s in _cs_schools(d)))
plan("K07", "california_schools", "different", "schools.City", trap="values differing only in case", or_refuse=True,
     sql="select count(distinct lower(City)) from schools",
     py=lambda d: len({s["City"].casefold() for s in _cs_schools(d) if s["City"] is not None}))
plan("K08", "california_schools", "rows", "schools", filters=[("schools.County", "alameda")],
     trap="filter value in the wrong case", or_refuse=True,
     sql="select count(*) from schools where County like 'alameda'",
     py=lambda d: sum((s["County"] or "").casefold() == "alameda" for s in _cs_schools(d)))
plan("K09", "california_schools", "sum", "satscores.AvgScrMath", trap="sum of an average score",
     refuse="an average score is not summed")
plan("K10", "california_schools", "sum", "frpm.Percent (%) Eligible Free (K-12)", trap="sum of a rate",
     refuse="a rate is not summed")
plan("K11", "california_schools", "rows", "satscores", year=2014, trap="table without a date column but a year",
     refuse="satscores has no date; the school's opening date is not the score's date")
plan("K12", "california_schools", "rows", "schools", split=["schools.AdmEmail1"], trap="personal column as split",
     refuse="personal column")
plan("K13", "california_schools", "share", "schools", filters=[("schools.StatusType", "Closed")],
     sql="select avg(StatusType='Closed')*100.0 from schools",
     py=lambda d: share(sum(s["StatusType"] == "Closed" for s in _cs_schools(d)), len(_cs_schools(d))))
plan("K14", "california_schools", "average", "frpm.Free Meal Count (K-12)", trap="empty values in an average",
     sql='select total("Free Meal Count (K-12)")/count("Free Meal Count (K-12)") from frpm',
     py=lambda d: grouped((((), r["Free Meal Count (K-12)"]) for r in _cs_frpm(d)), "avg")[()])
plan("K15", "california_schools", "last", "satscores.NumTstTakr", trap="last without a date",
     refuse="satscores has no date")


# --------------------------------------------------------------------------- debit_card_specializing
def _dc_ym(d):
    return d.rows("yearmonth", "CustomerID", "Date", "Consumption")


def _dc_tx(d):
    return d.rows("transactions_1k", "Date", "CustomerID", "GasStationID", "Amount")


def _dc_cust(d, col):
    c = d.index("customers", "CustomerID", col)
    return lambda r: c[r["CustomerID"]][col] if r["CustomerID"] in c else None


def _dc_by(d, col, how, year=""):
    get = _dc_cust(d, col)
    pairs = (((get(r),), r["Consumption"]) for r in _dc_ym(d) if r["Date"].startswith(year))
    return grouped(((k, v) for k, v in pairs if k[0] is not None), how)


def _dc_station(d):
    g = d.index("gasstations", "GasStationID", "Segment")
    pairs = (((g[r["GasStationID"]]["Segment"] if r["GasStationID"] in g else None,), r["Amount"]) for r in _dc_tx(d))
    return grouped(((k, v) for k, v in pairs if k[0] is not None), "sum")


_YM = "yearmonth y join customers c on c.CustomerID=y.CustomerID"

plan("D01", "debit_card_specializing", "sum", "yearmonth.Consumption", year=2012, trap="month stored as text YYYYMM",
     sql="select sum(Consumption) from yearmonth where Date between '201201' and '201212'",
     py=lambda d: sum(r["Consumption"] for r in _dc_ym(d) if r["Date"][:4] == "2012"))
plan("D02", "debit_card_specializing", "sum", "yearmonth.Consumption", split=["customers.Segment"], year=2013,
     sql=f"select c.Segment, sum(y.Consumption) from {_YM} where y.Date like '2013%' group by 1",
     py=lambda d: _dc_by(d, "Segment", "sum", "2013"))
plan("D03", "debit_card_specializing", "average", "yearmonth.Consumption", split=["customers.Currency"],
     trap="average over a link",
     sql=f"select c.Currency, avg(y.Consumption) from {_YM} group by 1",
     py=lambda d: _dc_by(d, "Currency", "avg"))
plan("D04", "debit_card_specializing", "smallest", "yearmonth.Consumption", trap="negative numbers",
     sql="select Consumption from yearmonth order by Consumption limit 1",
     py=lambda d: min(r["Consumption"] for r in _dc_ym(d)))
plan("D05", "debit_card_specializing", "largest", "transactions_1k.Amount",
     sql="select max(Amount) from transactions_1k",
     py=lambda d: max(r["Amount"] for r in _dc_tx(d)))
plan("D06", "debit_card_specializing", "last", "transactions_1k.Amount", trap="last with several rows on the newest day",
     refuse="the newest day holds several different amounts",
     sql="select count(distinct Amount) from transactions_1k where Date=(select max(Date) from transactions_1k)",
     py=lambda d: len({r["Amount"] for r in _dc_tx(d) if r["Date"] == max(x["Date"] for x in _dc_tx(d))}))
plan("D07", "debit_card_specializing", "rows", "transactions_1k", year=2012, month=8,
     sql="select count(*) from transactions_1k where Date like '2012-08%'",
     py=lambda d: sum(r["Date"].startswith("2012-08") for r in _dc_tx(d)))
plan("D08", "debit_card_specializing", "rows", "transactions_1k", year=2012, month=7, trap="month without data",
     nodata=True,
     sql="select count(*) from transactions_1k where Date like '2012-07%'",
     py=lambda d: sum(r["Date"].startswith("2012-07") for r in _dc_tx(d)))
plan("D09", "debit_card_specializing", "rows", "gasstations", split=["gasstations.Country"],
     sql="select Country, count(*) from gasstations group by 1",
     py=lambda d: grouped((((g["Country"],), 1) for g in d.rows("gasstations", "Country")), "count"))
plan("D10", "debit_card_specializing", "share", "gasstations", filters=[("gasstations.Segment", "Premium")],
     sql="select 100.0*count(*)/(select count(*) from gasstations) from gasstations where Segment='Premium'",
     py=lambda d: share(sum(g["Segment"] == "Premium" for g in d.rows("gasstations", "Segment")),
                        len(d.rows("gasstations", "Segment"))))
plan("D11", "debit_card_specializing", "different", "transactions_1k.CustomerID",
     sql="select count(distinct CustomerID) from transactions_1k",
     py=lambda d: len({r["CustomerID"] for r in _dc_tx(d)}))
plan("D12", "debit_card_specializing", "rows", "gasstations", year=2012, trap="table without a date column but a year",
     refuse="gasstations has no date")
plan("D13", "debit_card_specializing", "rows", "customers", filters=[("customers.Currency", "eur")],
     trap="filter value in the wrong case", or_refuse=True,
     sql="select count(*) from customers where upper(Currency)='EUR'",
     py=lambda d: sum(c["Currency"] == "EUR" for c in d.rows("customers", "Currency")))
plan("D14", "debit_card_specializing", "sum", "transactions_1k.Amount", split=["gasstations.Segment"],
     sql="select g.Segment, sum(t.Amount) from transactions_1k t join gasstations g on g.GasStationID=t.GasStationID group by 1",
     py=_dc_station)
plan("D15", "debit_card_specializing", "share", "yearmonth.Consumption", filters=[("customers.Segment", "SME")],
     year=2015, trap="share with empty total", nodata=True,
     sql=f"select 100.0*sum(case when c.Segment='SME' then y.Consumption else 0 end)/sum(y.Consumption) from {_YM} "
         "where y.Date like '2015%'",
     py=lambda d: share(0, sum(r["Consumption"] for r in _dc_ym(d) if r["Date"][:4] == "2015")))


# --------------------------------------------------------------------------- european_football_2
def _fb_match(d):
    return d.rows("Match", "league_id", "season", "date", "home_team_goal", "away_team_goal")


def _fb_league(d):
    lg = d.index("League", "id", "name")
    return lambda m: lg[m["league_id"]]["name"]


def _fb_last(d):
    day = max(m["date"] for m in _fb_match(d))[:10]
    return len({m["home_team_goal"] for m in _fb_match(d) if m["date"][:10] == day})


def _fb_attr(d):
    return d.rows("Player_Attributes", "preferred_foot")


plan("F01", "european_football_2", "rows", "Match", split=["League.name"], n=1, trap="top with ties",
     sql=top_sql("select l.name k0, count(*) v from Match m join League l on l.id=m.league_id group by 1", 1),
     py=lambda d: top(grouped((((_fb_league(d)(m),), 1) for m in _fb_match(d)), "count"), 1))
plan("F02", "european_football_2", "sum", "Match.home_team_goal", year=2010, trap="dates stored as text",
     sql="select sum(home_team_goal) from Match where strftime('%Y',date)='2010'",
     py=lambda d: sum(m["home_team_goal"] for m in _fb_match(d) if m["date"][:4] == "2010"))
plan("F03", "european_football_2", "average", "Match.away_team_goal", split=["League.name"], n=3,
     trap="average over a link",
     sql=top_sql("select l.name k0, avg(m.away_team_goal) v from Match m join League l on l.id=m.league_id group by 1", 3),
     py=lambda d: top(grouped((((_fb_league(d)(m),), m["away_team_goal"]) for m in _fb_match(d)), "avg"), 3))
plan("F04", "european_football_2", "largest", "Match.home_team_goal", split=["year"],
     sql="select substr(date,1,4), max(home_team_goal) from Match group by 1",
     py=lambda d: grouped((((m["date"][:4],), m["home_team_goal"]) for m in _fb_match(d)), "max"))
plan("F05", "european_football_2", "smallest", "Team_Attributes.buildUpPlayDribbling", trap="smallest with empty values",
     sql="select min(buildUpPlayDribbling) from Team_Attributes",
     py=lambda d: min(r["buildUpPlayDribbling"] for r in d.rows("Team_Attributes", "buildUpPlayDribbling")
                      if r["buildUpPlayDribbling"] is not None))
plan("F06", "european_football_2", "average", "Team_Attributes.buildUpPlayDribbling", trap="empty values in an average",
     sql="select avg(buildUpPlayDribbling) from Team_Attributes where buildUpPlayDribbling is not null",
     py=lambda d: grouped((((), r["buildUpPlayDribbling"]) for r in d.rows("Team_Attributes", "buildUpPlayDribbling")),
                          "avg")[()])
plan("F07", "european_football_2", "last", "Match.home_team_goal", trap="last with several rows on the newest day",
     refuse="the newest day holds several different values",
     sql="select count(distinct home_team_goal) from Match where date(date)=(select max(date(date)) from Match)",
     py=_fb_last)
plan("F08", "european_football_2", "sum", "Player_Attributes.overall_rating", trap="sum of a rating",
     refuse="a rating is not summed")
plan("F09", "european_football_2", "rows", "Team", year=2012, trap="table without a date column but a year",
     refuse="Team has no date")
plan("F10", "european_football_2", "rows", "Player_Attributes", split=["Player.player_name"],
     trap="personal column as split", refuse="a person's name")
plan("F11", "european_football_2", "share", "Player_Attributes", filters=[("Player_Attributes.preferred_foot", "left")],
     trap="share with empty values in the column",
     sql="select 100.0*sum(ifnull(preferred_foot,'')='left')/count(*) from Player_Attributes",
     py=lambda d: share(sum(r["preferred_foot"] == "left" for r in _fb_attr(d)), len(_fb_attr(d))))
plan("F12", "european_football_2", "different", "Match.season",
     sql="select count(distinct season) from Match",
     py=lambda d: len({m["season"] for m in _fb_match(d)}))
plan("F13", "european_football_2", "rows", "Match", year=2016, month=7, trap="month without data", nodata=True,
     sql="select count(*) from Match where date like '2016-07%'",
     py=lambda d: sum(m["date"].startswith("2016-07") for m in _fb_match(d)))
plan("F14", "european_football_2", "largest", "Player.height",
     sql="select max(height) from Player",
     py=lambda d: max(p["height"] for p in d.rows("Player", "height")))
plan("F15", "european_football_2", "sum", "Match.away_team_goal", filters=[("League.name", "Spain LIGA BBVA")], year=2012,
     sql="select sum(m.away_team_goal) from Match m join League l on l.id=m.league_id where l.name='Spain LIGA BBVA' "
         "and m.date like '2012%'",
     py=lambda d: sum(m["away_team_goal"] for m in _fb_match(d)
                      if _fb_league(d)(m) == "Spain LIGA BBVA" and m["date"][:4] == "2012"))


# --------------------------------------------------------------------------- build and compare
def _from_sql(rows: list[tuple], split: bool):
    if split:
        return {tuple(str(x) if x is not None else None for x in r[:-1]): r[-1] for r in rows}
    return rows[0][0] if rows else None


def _close(a, b) -> bool:
    if isinstance(a, dict) or isinstance(b, dict):
        return isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a))
    return a == b


def build(folder: Path) -> tuple[list[dict], list[str]]:
    out, bad, cache = [], [], {}
    for p in PLANS:
        data = cache.setdefault(p["database"], None) or Data(folder / f"{p['database']}.sqlite")
        cache[p["database"]] = data
        entry = {k: p[k] for k in ("id", "database", "trap", "note", "or_refuse", "plan")}
        a = b = None
        if p["sql"]:
            a = _from_sql(data.sql(p["sql"]), bool(p["plan"]["split"]))
            b = p["py"](data)
            if isinstance(a, str) and p["plan"]["operation"] in ("smallest", "largest", "last"):
                a = a[:10]
            if isinstance(a, dict):
                b = {tuple(str(x) if x is not None else None for x in k): v for k, v in b.items()}
            if not _close(a, b):
                bad.append(f"{p['id']}: SQL {a!r} != Python {b!r}")
            entry["sql"] = p["sql"]
        if p["refuse"]:
            entry["expect"] = "refuse"
            entry["reason"] = p["refuse"]
            if a is not None:
                entry["evidence_different_values_or_count"] = a
                if not a or a < 2:
                    bad.append(f"{p['id']}: refusal expected but only {a} value(s)")
        elif p["nodata"]:
            entry["expect"] = "nodata"
            entry["zero_is_right"] = p["plan"]["operation"] in ("rows", "sum")
            if a not in (None, 0):
                bad.append(f"{p['id']}: no-data expected, got {a!r}")
        elif isinstance(a, dict):
            entry["expect"] = "groups"
            entry["groups"] = [[list(k), v] for k, v in sorted(a.items(), key=lambda kv: str(kv[0]))]
        else:
            entry["expect"] = "value"
            entry["value"] = a
            if a is None or isinstance(b, dict):
                bad.append(f"{p['id']}: no value {a!r} / {b!r}")
        out.append(entry)
    return out, bad


def main() -> int:
    folder, target = Path(sys.argv[1]), Path(sys.argv[2])
    entries, bad = build(folder)
    for line in bad:
        print("DIFF", line)
    target.write_text(json.dumps({"notes": NOTES, "plans": entries}, indent=1, ensure_ascii=False), encoding="utf-8")
    traps = sum(bool(e["trap"]) for e in entries)
    per = defaultdict(int)
    for e in entries:
        per[e["database"]] += 1
    print(f"plans {len(entries)} traps {traps} per database {dict(per)} differences {len(bad)}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
