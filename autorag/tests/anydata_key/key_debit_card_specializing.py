"""KEY, NOT FOR BUILDERS. Debit card / gas stations (retail finance)."""
from autorag.tests.anydata_key import q

# Only one foreign key is declared in the original; these three are true by meaning (written before the run).
EXTRA_TRUE_LINKS = [("transactions_1k", "CustomerID", "customers", "CustomerID"), ("transactions_1k", "GasStationID", "gasstations", "GasStationID"),
                    ("transactions_1k", "ProductID", "products", "ProductID")]
ADDITIVITY = {("yearmonth", "Consumption"): "additive", ("transactions_1k", "Amount"): "additive", ("transactions_1k", "Price"): "additive"}
T = "transactions_1k"
QUESTIONS = [
    q("q01", "Total consumption", "yearmonth", "SUM(<yearmonth.Consumption>)", "SELECT SUM(Consumption) FROM yearmonth", meas=(("yearmonth", "Consumption"),)),
    q("q02", "Consumption per customer currency", "yearmonth", "<customers.Currency>, SUM(<yearmonth.Consumption>)",
      "SELECT c.Currency, SUM(y.Consumption) FROM yearmonth y JOIN customers c ON c.CustomerID=y.CustomerID GROUP BY c.Currency",
      tables=("customers",), group="<customers.Currency>", meas=(("yearmonth", "Consumption"),), links=(("yearmonth", "CustomerID", "customers", "CustomerID"),)),
    q("q03", "Consumption per customer segment", "yearmonth", "<customers.Segment>, SUM(<yearmonth.Consumption>)",
      "SELECT c.Segment, SUM(y.Consumption) FROM yearmonth y JOIN customers c ON c.CustomerID=y.CustomerID GROUP BY c.Segment",
      tables=("customers",), group="<customers.Segment>", meas=(("yearmonth", "Consumption"),), links=(("yearmonth", "CustomerID", "customers", "CustomerID"),)),
    q("q04", "Revenue per gas station country", T, "<gasstations.Country>, SUM(<transactions_1k.Price>)",
      "SELECT g.Country, SUM(t.Price) FROM transactions_1k t JOIN gasstations g ON g.GasStationID=t.GasStationID GROUP BY g.Country",
      tables=("gasstations",), group="<gasstations.Country>", meas=((T, "Price"),), links=((T, "GasStationID", "gasstations", "GasStationID"),)),
    q("q05", "Items bought per product", T, "<products.Description>, SUM(<transactions_1k.Amount>)",
      "SELECT p.Description, SUM(t.Amount) FROM transactions_1k t JOIN products p ON p.ProductID=t.ProductID GROUP BY p.Description",
      tables=("products",), group="<products.Description>", meas=((T, "Amount"),), links=((T, "ProductID", "products", "ProductID"),)),
    q("q06", "Transactions per customer segment", T, "<customers.Segment>, COUNT(<transactions_1k.TransactionID>)",
      "SELECT c.Segment, COUNT(t.TransactionID) FROM transactions_1k t JOIN customers c ON c.CustomerID=t.CustomerID GROUP BY c.Segment",
      tables=("customers",), group="<customers.Segment>", links=((T, "CustomerID", "customers", "CustomerID"),)),
    q("q07", "Consumption per month", "yearmonth", "<yearmonth.Date>, SUM(<yearmonth.Consumption>)",
      "SELECT Date, SUM(Consumption) FROM yearmonth GROUP BY Date", group="<yearmonth.Date>", meas=(("yearmonth", "Consumption"),)),
    q("q08", "Transactions per gas station segment", T, "<gasstations.Segment>, COUNT(<transactions_1k.TransactionID>)",
      "SELECT g.Segment, COUNT(t.TransactionID) FROM transactions_1k t JOIN gasstations g ON g.GasStationID=t.GasStationID GROUP BY g.Segment",
      tables=("gasstations",), group="<gasstations.Segment>", links=((T, "GasStationID", "gasstations", "GasStationID"),)),
    q("q09", "Customers per currency", "customers", "<customers.Currency>, COUNT(<customers.CustomerID>)",
      "SELECT Currency, COUNT(CustomerID) FROM customers GROUP BY Currency", group="<customers.Currency>"),
    q("q10", "Revenue per gas station chain", T, "<gasstations.ChainID>, SUM(<transactions_1k.Price>)",
      "SELECT g.ChainID, SUM(t.Price) FROM transactions_1k t JOIN gasstations g ON g.GasStationID=t.GasStationID GROUP BY g.ChainID",
      tables=("gasstations",), group="<gasstations.ChainID>", meas=((T, "Price"),), links=((T, "GasStationID", "gasstations", "GasStationID"),)),
]
