import json, sqlite3, sys
from pathlib import Path

def j(*t): return " ".join(t)
C="car_retails"; B="beer_factory"
OD="FROM orderdetails d JOIN orders o USING(orderNumber)"
ODP=OD+" JOIN products p USING(productCode)"
TB='FROM "transaction" t JOIN rootbeer r USING(RootBeerID) JOIN rootbeerbrand b ON b.BrandID=r.BrandID'
MINE={
's01':["SELECT COUNT(DISTINCT o.orderNumber) %s WHERE p.productLine='Planes' AND o.orderDate LIKE '2004%%'"%ODP],
's02':["SELECT COUNT(*) %s WHERE p.productLine='Planes' AND o.orderDate LIKE '2004%%'"%ODP],
's03':["SELECT AVG(v) FROM (SELECT SUM(d.quantityOrdered*d.priceEach) v %s WHERE o.orderDate LIKE '2004%%' GROUP BY o.orderNumber)"%OD],
's04':["SELECT AVG(d.quantityOrdered*d.priceEach) %s WHERE o.orderDate LIKE '2004%%'"%OD],
's05':["SELECT COUNT(*) FROM \"transaction\" WHERE TransactionDate LIKE '2014-07%'"],
's06':["SELECT COUNT(DISTINCT CustomerID) FROM \"transaction\" WHERE TransactionDate LIKE '2014-07%'"],
's07':["SELECT COUNT(*) FROM orders WHERE orderDate LIKE '2005%'"],
's08':["SELECT COUNT(*) FROM orders WHERE shippedDate LIKE '2005%'"],
's09':["SELECT SUM(d.quantityOrdered*d.priceEach) %s WHERE o.orderDate LIKE '2004%%'"%OD],
's10':["SELECT SUM(d.quantityOrdered*d.priceEach) %s WHERE o.shippedDate LIKE '2004%%'"%OD],
's11':["SELECT COUNT(*) FROM rootbeer r JOIN rootbeerbrand b USING(BrandID) WHERE b.BrandName='A&W' AND r.PurchaseDate LIKE '2014%'",
       "SELECT COUNT(*) %s WHERE b.BrandName='A&W' AND t.TransactionDate LIKE '2014%%'"%TB],
's12':["SELECT COUNT(*) %s WHERE b.BrandName='A&W' AND t.TransactionDate LIKE '2014%%'"%TB],
's13':["SELECT COUNT(*) FROM rootbeerbrand WHERE CornSyrup='TRUE' AND AvailableInCans='TRUE'"],
's14':["SELECT COUNT(*) FROM rootbeerbrand WHERE CornSyrup='TRUE' AND AvailableInCans='TRUE' AND ArtificialSweetener='FALSE'"],
's15':["SELECT COUNT(*) FROM orders WHERE shippedDate>requiredDate"],
's16':["SELECT COUNT(*) FROM orders WHERE julianday(shippedDate)-julianday(requiredDate)>3"],
's17':["SELECT COUNT(*) FROM rootbeerbrand WHERE AvailableInCans='TRUE'"],
's18':["SELECT COUNT(*) FROM rootbeerbrand WHERE AvailableInCans='TRUE' AND AvailableInBottles='FALSE' AND AvailableInKegs='FALSE'"],
's19':["SELECT COUNT(*) FROM customers WHERE city='Boston'"],
's20':["SELECT COUNT(*) FROM employees e JOIN offices f USING(officeCode) WHERE f.city='Boston'"],
's21':["SELECT COUNT(*) FROM customers WHERE City='Sacramento'"],
's22':["SELECT COUNT(*) FROM \"transaction\" t JOIN location l USING(LocationID) WHERE l.City='Sacramento'"],
's23':["SELECT COUNT(DISTINCT o.customerNumber) %s WHERE p.productLine='Classic Cars'"%ODP],
's24':["SELECT COUNT(DISTINCT o.orderNumber) %s WHERE p.productLine='Classic Cars'"%ODP],
's25':["SELECT CurrentRetailPrice FROM rootbeerbrand WHERE BrandName='A&W'"],
's26':["SELECT AVG(t.PurchasePrice) %s WHERE b.BrandName='A&W'"%TB],
's27':["SELECT COUNT(DISTINCT v.CustomerID) FROM rootbeerreview v JOIN rootbeerbrand b USING(BrandID) WHERE b.BrandName='River City' AND v.StarRating=5"],
's28':["SELECT COUNT(*) FROM rootbeerreview v JOIN rootbeerbrand b USING(BrandID) WHERE b.BrandName='River City' AND v.StarRating=5"],
's29':["SELECT COUNT(*) FROM customers WHERE country='Germany'"],
's30':["SELECT COUNT(*) FROM customers WHERE country='France'"],
's31':["SELECT SUM(amount) FROM payments WHERE paymentDate LIKE '2005%'"],
's32':["SELECT SUM(amount) FROM payments WHERE paymentDate LIKE '2004%'"],
's33':["SELECT COUNT(*) FROM customers WHERE country='Australia'"],
's34':["SELECT p.productName,SUM(d.quantityOrdered) n %s WHERE o.orderDate LIKE '2003%%' GROUP BY p.productCode ORDER BY n DESC LIMIT 5"%ODP],
's35':["SELECT SUM(d.quantityOrdered*d.priceEach) %s WHERE p.productLine='Motorcycles'"%ODP],
's36':["SELECT COUNT(*) FROM (SELECT customerNumber FROM payments WHERE paymentDate BETWEEN '2003-01-01' AND '2004-12-31' GROUP BY customerNumber HAVING COUNT(*)>3)"],
's37':["SELECT SUM(a.amount) FROM payments a JOIN customers c USING(customerNumber) WHERE c.country='USA'"],
's38':["SELECT productName,quantityInStock FROM products WHERE productLine='Motorcycles' ORDER BY quantityInStock DESC LIMIT 6"],
's39':["SELECT COUNT(*) FROM employees e JOIN offices f USING(officeCode) WHERE f.city='Paris'"],
's40':["SELECT COUNT(*) FROM orders WHERE status='In Process'"],
's44':["SELECT AVG(PurchasePrice) FROM \"transaction\"","SELECT AVG(t.PurchasePrice-b.WholesaleCost) %s"%TB],
's49':["SELECT COUNT(*) FROM offices WHERE country='USA'"],
's50':["SELECT COUNT(*) FROM rootbeerbrand WHERE Caffeinated='TRUE'"],
's51':["SELECT COUNT(*) FROM \"transaction\" WHERE CreditCardType='Visa'"],
's52':["SELECT COUNT(*) FROM customers WHERE Gender='M'"],
's53':["SELECT SUM(d.quantityOrdered*d.priceEach) %s WHERE p.productLine='Planes' AND o.orderDate LIKE '2004%%'"%ODP],
's54':["SELECT customerNumber,SUM(amount) s FROM payments GROUP BY customerNumber ORDER BY s DESC LIMIT 2"],
's55':["SELECT COUNT(DISTINCT o.customerNumber) %s WHERE p.productLine='Classic Cars' AND o.orderDate LIKE '2004%%'"%ODP],
's56':["SELECT SUM(d.quantityOrdered) %s WHERE o.shippedDate LIKE '2004%%'"%OD],
's57':["SELECT COUNT(*) FROM employees e JOIN offices f USING(officeCode) WHERE f.city='Paris'"],
's58':["SELECT city,COUNT(*) n FROM customers GROUP BY city ORDER BY n DESC LIMIT 3"],
's59':["SELECT SUM(quantityInStock) FROM products"],
's60':["SELECT SUM(amount) FROM payments"],
's61':["SELECT SUM(quantityInStock) FROM products WHERE productLine='Classic Cars'"],
's62':["SELECT SUM(a.amount) FROM payments a JOIN customers c USING(customerNumber) WHERE c.country='USA' AND a.paymentDate LIKE '2004%'"],
's63':["SELECT COUNT(*) FROM customers WHERE customerNumber NOT IN (SELECT customerNumber FROM payments)"],
's64':["SELECT COUNT(*) FROM orders WHERE shippedDate>requiredDate AND shippedDate LIKE '2004%'","SELECT COUNT(*) FROM orders WHERE shippedDate>requiredDate AND orderDate LIKE '2004%'"],
's66':["SELECT SUM(d.quantityOrdered*d.priceEach) v %s WHERE o.orderDate LIKE '2004%%' GROUP BY o.orderNumber ORDER BY v DESC LIMIT 1"%OD,
       "SELECT MAX(amount) FROM payments WHERE paymentDate LIKE '2004%'"],
's68':["SELECT COUNT(*) FROM customers WHERE FirstPurchaseDate LIKE '2014%'"],
's69':["SELECT COUNT(*) %s WHERE r.ContainerType='Bottle' AND t.TransactionDate LIKE '2014-07%%'"%TB],
's70':["SELECT b.BrandName,SUM(t.PurchasePrice) s %s GROUP BY b.BrandID ORDER BY s DESC LIMIT 3"%TB],
's71':["SELECT COUNT(*) FROM customers WHERE SubscribedToEmailList='TRUE'"],
's72':["SELECT AVG(t.PurchasePrice) %s WHERE r.ContainerType='Bottle'"%TB],
's73':["SELECT COUNT(*) FROM rootbeerreview WHERE StarRating=5 AND ReviewDate LIKE '2014%'"],
's74':["SELECT COUNT(*) FROM customers WHERE Gender='F'"],
's75':["SELECT City,COUNT(*) n FROM customers GROUP BY City ORDER BY n DESC LIMIT 3"],
's76':["SELECT COUNT(*) %s WHERE r.ContainerType='Can' AND t.TransactionDate LIKE '2014%%'"%TB],
's77':["SELECT COUNT(*) FROM rootbeerbrand WHERE Alcoholic='FALSE'"],
's78':["SELECT COUNT(*) FROM customers WHERE SubscribedToEmailList='TRUE' AND City='Sacramento'"],
}
LATE="SELECT COUNT(*) FROM orders WHERE julianday(shippedDate)-julianday(requiredDate)>%d"
BR="SELECT COUNT(*) FROM rootbeerbrand WHERE %s='TRUE'"
ONLY=BR+" AND %s='FALSE' AND %s='FALSE'"
RV="SELECT b.BrandName,COUNT(DISTINCT v.CustomerID),COUNT(*) FROM rootbeerreview v JOIN rootbeerbrand b USING(BrandID) WHERE v.StarRating=%d GROUP BY b.BrandID ORDER BY COUNT(*)-COUNT(DISTINCT v.CustomerID) DESC, COUNT(*) DESC LIMIT 6"
EXTRA=[
(C,"p08 late days>n n=0..5",[LATE%n for n in range(6)]),
(C,"p08 late distribution (days,count)",["SELECT CAST(julianday(shippedDate)-julianday(requiredDate) AS INT) d,COUNT(*) FROM orders WHERE shippedDate IS NOT NULL GROUP BY d ORDER BY d DESC LIMIT 14"]),
(C,"p08 shipped before required by >n n=0,3,5,7",["SELECT COUNT(*) FROM orders WHERE julianday(requiredDate)-julianday(shippedDate)>%d"%n for n in (0,3,5,7)]),
(C,"p08 days to ship >n n=1,3,5,7",["SELECT COUNT(*) FROM orders WHERE julianday(shippedDate)-julianday(orderDate)>%d"%n for n in (1,3,5,7)]),
(B,"p09 any/only cans,bottles,kegs",[BR%'AvailableInCans',ONLY%('AvailableInCans','AvailableInBottles','AvailableInKegs'),BR%'AvailableInBottles',ONLY%('AvailableInBottles','AvailableInCans','AvailableInKegs'),BR%'AvailableInKegs',ONLY%('AvailableInKegs','AvailableInCans','AvailableInBottles')]),
(C,"p10 city,customers,employees",["SELECT x.city,(SELECT COUNT(*) FROM customers c WHERE c.city=x.city),(SELECT COUNT(*) FROM employees e JOIN offices f USING(officeCode) WHERE f.city=x.city) FROM offices x"]),
(B,"p14 brand,customers,reviews 5 star",[RV%5]),
(B,"p14 brand,customers,reviews 4 star",[RV%4]),
(B,"p14 brand,customers,reviews 1 star",[RV%1]),
(B,"s68 first purchase by year",["SELECT substr(FirstPurchaseDate,1,4) y,COUNT(*) FROM customers GROUP BY y"]),
(B,"transaction / rootbeer purchase years",["SELECT substr(TransactionDate,1,4) y,COUNT(*) FROM \"transaction\" GROUP BY y","SELECT substr(PurchaseDate,1,4) y,COUNT(*) FROM rootbeer GROUP BY y"]),
(B,"value spellings",["SELECT DISTINCT ContainerType FROM rootbeer","SELECT DISTINCT CreditCardType FROM \"transaction\"","SELECT DISTINCT Gender FROM customers","SELECT DISTINCT SubscribedToEmailList FROM customers","SELECT DISTINCT AvailableInCans,CornSyrup,Alcoholic FROM rootbeerbrand"]),
]

def run(db, q):
    try:
        cur = sqlite3.connect(f"file:{Path(sys.argv[1])/(db+'.sqlite')}?mode=ro", uri=True).execute(q)
        rows = cur.fetchmany(15)
        return json.dumps(rows, ensure_ascii=False)[:400]
    except Exception as e:
        return "ERROR " + str(e)

d = json.loads(Path("sentences.json").read_text(encoding="utf-8"))
items = d if isinstance(d, list) else next(v for v in d.values() if isinstance(v, list))
for q in items:
    i, db = q["id"], q["database"]
    stored = q.get("sql")
    print(f"== {i} {db} kind={q.get('kind')} pair={q.get('pair')} prot={q.get('protected_name')}")
    for m in MINE.get(i, []):
        print("  MINE  ", run(db, m))
    if stored:
        for s in (stored if isinstance(stored, list) else [stored]):
            print("  STORED", run(db, s) if isinstance(s, str) else s)
    else:
        print("  STORED none")
for db, name, qs in EXTRA:
    print("## " + name)
    for q in qs:
        print("   ", run(db, q))
