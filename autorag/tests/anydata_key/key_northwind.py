"""KEY, NOT FOR BUILDERS. Northwind (trade)."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY = {("Order Details", "UnitPrice"): "non-additive", ("Order Details", "Quantity"): "additive", ("Order Details", "Discount"): "non-additive",
              ("Orders", "Freight"): "additive", ("Products", "UnitsInStock"): "semi-additive", ("Products", "UnitPrice"): "non-additive"}
OD = "Order Details"
QUESTIONS = [
    q("q01", "Total order value after discount", OD, "SUM(<Order Details.UnitPrice>*<Order Details.Quantity>*(1-<Order Details.Discount>))",
      'SELECT SUM(UnitPrice*Quantity*(1-Discount)) FROM "Order Details"',
      meas=((OD, "UnitPrice"), (OD, "Quantity"), (OD, "Discount"))),
    q("q02", "Revenue per category", OD, "<Categories.CategoryName>, SUM(<Order Details.UnitPrice>*<Order Details.Quantity>)",
      'SELECT c.CategoryName, SUM(d.UnitPrice*d.Quantity) FROM "Order Details" d JOIN Products p ON p.ProductID=d.ProductID JOIN Categories c ON c.CategoryID=p.CategoryID GROUP BY c.CategoryName',
      tables=("Products", "Categories"), group="<Categories.CategoryName>", meas=((OD, "UnitPrice"), (OD, "Quantity")),
      links=((OD, "ProductID", "Products", "ProductID"), ("Products", "CategoryID", "Categories", "CategoryID"))),
    q("q03", "Orders per customer country", "Orders", "<Customers.Country>, COUNT(<Orders.OrderID>)",
      "SELECT c.Country, COUNT(o.OrderID) FROM Orders o JOIN Customers c ON c.CustomerID=o.CustomerID GROUP BY c.Country",
      tables=("Customers",), group="<Customers.Country>", links=(("Orders", "CustomerID", "Customers", "CustomerID"),)),
    q("q04", "Orders per employee", "Orders", "<Employees.EmployeeID>, COUNT(<Orders.OrderID>)",
      "SELECT e.EmployeeID, COUNT(o.OrderID) FROM Orders o JOIN Employees e ON e.EmployeeID=o.EmployeeID GROUP BY e.EmployeeID",
      tables=("Employees",), group="<Employees.EmployeeID>", links=(("Orders", "EmployeeID", "Employees", "EmployeeID"),)),
    q("q05", "Freight per shipper", "Orders", "<Shippers.CompanyName>, SUM(<Orders.Freight>)",
      "SELECT s.CompanyName, SUM(o.Freight) FROM Orders o JOIN Shippers s ON s.ShipperID=o.ShipVia GROUP BY s.CompanyName",
      tables=("Shippers",), group="<Shippers.CompanyName>", meas=(("Orders", "Freight"),), links=(("Orders", "ShipVia", "Shippers", "ShipperID"),)),
    q("q06", "Products per supplier", "Products", "<Suppliers.CompanyName>, COUNT(<Products.ProductID>)",
      "SELECT s.CompanyName, COUNT(p.ProductID) FROM Products p JOIN Suppliers s ON s.SupplierID=p.SupplierID GROUP BY s.CompanyName",
      tables=("Suppliers",), group="<Suppliers.CompanyName>", links=(("Products", "SupplierID", "Suppliers", "SupplierID"),)),
    q("q07", "Units in stock per category", "Products", "<Categories.CategoryName>, SUM(<Products.UnitsInStock>)",
      "SELECT c.CategoryName, SUM(p.UnitsInStock) FROM Products p JOIN Categories c ON c.CategoryID=p.CategoryID GROUP BY c.CategoryName",
      tables=("Categories",), group="<Categories.CategoryName>", meas=(("Products", "UnitsInStock"),), links=(("Products", "CategoryID", "Categories", "CategoryID"),)),
    q("q08", "Orders per year", "Orders", "SUBSTR(<Orders.OrderDate>,1,4), COUNT(<Orders.OrderID>)",
      "SELECT SUBSTR(OrderDate,1,4), COUNT(OrderID) FROM Orders GROUP BY SUBSTR(OrderDate,1,4)", group="SUBSTR(<Orders.OrderDate>,1,4)"),
    q("q09", "Employee territory assignments per region", "EmployeeTerritories", "<Regions.RegionDescription>, COUNT(<EmployeeTerritories.EmployeeID>)",
      "SELECT r.RegionDescription, COUNT(et.EmployeeID) FROM EmployeeTerritories et JOIN Territories t ON t.TerritoryID=et.TerritoryID JOIN Regions r ON r.RegionID=t.RegionID GROUP BY r.RegionDescription",
      tables=("Territories", "Regions"), group="<Regions.RegionDescription>",
      links=(("EmployeeTerritories", "TerritoryID", "Territories", "TerritoryID"), ("Territories", "RegionID", "Regions", "RegionID"))),
    q("q10", "Quantity sold per supplier", OD, "<Suppliers.CompanyName>, SUM(<Order Details.Quantity>)",
      'SELECT s.CompanyName, SUM(d.Quantity) FROM "Order Details" d JOIN Products p ON p.ProductID=d.ProductID JOIN Suppliers s ON s.SupplierID=p.SupplierID GROUP BY s.CompanyName',
      tables=("Products", "Suppliers"), group="<Suppliers.CompanyName>", meas=((OD, "Quantity"),),
      links=((OD, "ProductID", "Products", "ProductID"), ("Products", "SupplierID", "Suppliers", "SupplierID"))),
]
