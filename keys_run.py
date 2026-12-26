import json, sqlite3, sys
from pathlib import Path
E="SELECT COUNT(*) FROM orders WHERE status='Shipped' AND julianday(requiredDate)-julianday(shippedDate)>%d"
RV='FROM rootbeerreview WHERE StarRating=5'
Q=[("car_retails",E%0),("car_retails",E%3),
("car_retails","SELECT COUNT(*) FROM orders WHERE status='Shipped' AND shippedDate<requiredDate"),
("beer_factory","SELECT COUNT(DISTINCT CustomerID) "+RV),("beer_factory","SELECT COUNT(*) "+RV),
("beer_factory","SELECT substr(ReviewDate,1,4),COUNT(DISTINCT CustomerID),COUNT(*) "+RV+" GROUP BY 1"),
("beer_factory","SELECT COUNT(*) FROM (SELECT CustomerID,BrandID FROM rootbeerreview GROUP BY 1,2 HAVING COUNT(*)>1)"),
("car_retails","SELECT city FROM customers GROUP BY city HAVING COUNT(*)=(SELECT MAX(n) FROM (SELECT COUNT(*) n FROM customers GROUP BY city)) ORDER BY city"),
("car_retails","SELECT customerNumber,customerName FROM customers WHERE customerNumber IN (141,124)"),
]
def run(db, q):
    try:
        cur = sqlite3.connect(f"file:{Path(sys.argv[1])/(db+'.sqlite')}?mode=ro", uri=True).execute(q)
        rows = cur.fetchmany(15)
        return json.dumps(rows, ensure_ascii=False)[:400]
    except Exception as e:
        return "ERROR " + str(e)

for db,q in Q:
    print(q,"=>",run(db,q))
