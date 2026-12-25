"""KEY, NOT FOR BUILDERS. Financial (banking) - unseen check. Declared links only; questions written from the published schema."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY: dict = {}
_AC = ("account", "district_id", "district", "district_id")
QUESTIONS = [
    q("q01", "Number of accounts", "account", "COUNT(<account.account_id>)", "SELECT COUNT(account_id) FROM account"),
    q("q02", "Accounts per statement frequency", "account", "<account.frequency>, COUNT(<account.account_id>)",
      "SELECT frequency, COUNT(account_id) FROM account GROUP BY frequency", group="<account.frequency>"),
    q("q03", "Clients per gender", "client", "<client.gender>, COUNT(<client.client_id>)",
      "SELECT gender, COUNT(client_id) FROM client GROUP BY gender", group="<client.gender>"),
    q("q04", "Loan amount per account frequency", "loan", "<account.frequency>, SUM(<loan.amount>)",
      "SELECT a.frequency, SUM(l.amount) FROM loan l JOIN account a ON a.account_id=l.account_id GROUP BY a.frequency",
      tables=("account",), group="<account.frequency>", meas=(("loan", "amount"),), links=(("loan", "account_id", "account", "account_id"),)),
    q("q05", "Transactions per account frequency", "trans", "<account.frequency>, COUNT(<trans.trans_id>)",
      "SELECT a.frequency, COUNT(t.trans_id) FROM trans t JOIN account a ON a.account_id=t.account_id GROUP BY a.frequency",
      tables=("account",), group="<account.frequency>", links=(("trans", "account_id", "account", "account_id"),)),
    q("q06", "Transaction amount per transaction type", "trans", "<trans.type>, SUM(<trans.amount>)",
      "SELECT type, SUM(amount) FROM trans GROUP BY type", group="<trans.type>", meas=(("trans", "amount"),)),
    q("q07", "Cards per client gender", "card", "<client.gender>, COUNT(<card.card_id>)",
      "SELECT c.gender, COUNT(k.card_id) FROM card k JOIN disp d ON d.disp_id=k.disp_id JOIN client c ON c.client_id=d.client_id GROUP BY c.gender",
      tables=("disp", "client"), group="<client.gender>",
      links=(("card", "disp_id", "disp", "disp_id"), ("disp", "client_id", "client", "client_id"))),
    q("q08", "Accounts per district name", "account", "<district.A2>, COUNT(<account.account_id>)",
      "SELECT d.A2, COUNT(a.account_id) FROM account a JOIN district d ON d.district_id=a.district_id GROUP BY d.A2",
      tables=("district",), group="<district.A2>", links=(_AC,)),
    q("q09", "Loans per status", "loan", "<loan.status>, COUNT(<loan.loan_id>)",
      "SELECT status, COUNT(loan_id) FROM loan GROUP BY status", group="<loan.status>"),
    q("q10", "Standing-order amount per district name of the account", "order", "<district.A2>, SUM(<order.amount>)",
      'SELECT d.A2, SUM(o.amount) FROM "order" o JOIN account a ON a.account_id=o.account_id JOIN district d ON d.district_id=a.district_id GROUP BY d.A2',
      tables=("account", "district"), group="<district.A2>", meas=(("order", "amount"),),
      links=(("order", "account_id", "account", "account_id"), _AC)),
]
