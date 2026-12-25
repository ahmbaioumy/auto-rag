"""KEY, NOT FOR BUILDERS. Student club (club management) - unseen check. Declared links only."""
from autorag.tests.anydata_key import q

EXTRA_TRUE_LINKS: list[tuple[str, str, str, str]] = []
ADDITIVITY: dict = {}
QUESTIONS = [
    q("q01", "Number of members", "member", "COUNT(<member.member_id>)", "SELECT COUNT(member_id) FROM member"),
    q("q02", "Members per position", "member", "<member.position>, COUNT(<member.member_id>)",
      "SELECT position, COUNT(member_id) FROM member GROUP BY position", group="<member.position>"),
    q("q03", "Budget amount per event type", "budget", "<event.type>, SUM(<budget.amount>)",
      "SELECT e.type, SUM(b.amount) FROM budget b JOIN event e ON e.event_id=b.link_to_event GROUP BY e.type",
      tables=("event",), group="<event.type>", meas=(("budget", "amount"),), links=(("budget", "link_to_event", "event", "event_id"),)),
    q("q04", "Expense cost per member position", "expense", "<member.position>, SUM(<expense.cost>)",
      "SELECT m.position, SUM(x.cost) FROM expense x JOIN member m ON m.member_id=x.link_to_member GROUP BY m.position",
      tables=("member",), group="<member.position>", meas=(("expense", "cost"),), links=(("expense", "link_to_member", "member", "member_id"),)),
    q("q05", "Income amount per source", "income", "<income.source>, SUM(<income.amount>)",
      "SELECT source, SUM(amount) FROM income GROUP BY source", group="<income.source>", meas=(("income", "amount"),)),
    q("q06", "Attendances per event type", "attendance", "<event.type>, COUNT(<attendance.link_to_member>)",
      "SELECT e.type, COUNT(a.link_to_member) FROM attendance a JOIN event e ON e.event_id=a.link_to_event GROUP BY e.type",
      tables=("event",), group="<event.type>", links=(("attendance", "link_to_event", "event", "event_id"),)),
    q("q07", "Members per college", "member", "<major.college>, COUNT(<member.member_id>)",
      "SELECT j.college, COUNT(m.member_id) FROM member m JOIN major j ON j.major_id=m.link_to_major GROUP BY j.college",
      tables=("major",), group="<major.college>", links=(("member", "link_to_major", "major", "major_id"),)),
    q("q08", "Members per state", "member", "<zip_code.short_state>, COUNT(<member.member_id>)",
      "SELECT z.short_state, COUNT(m.member_id) FROM member m JOIN zip_code z ON z.zip_code=m.zip GROUP BY z.short_state",
      tables=("zip_code",), group="<zip_code.short_state>", links=(("member", "zip", "zip_code", "zip_code"),)),
    q("q09", "Expense cost per budget category", "expense", "<budget.category>, SUM(<expense.cost>)",
      "SELECT b.category, SUM(x.cost) FROM expense x JOIN budget b ON b.budget_id=x.link_to_budget GROUP BY b.category",
      tables=("budget",), group="<budget.category>", meas=(("expense", "cost"),), links=(("expense", "link_to_budget", "budget", "budget_id"),)),
    q("q10", "Expense cost per event type via budget", "expense", "<event.type>, SUM(<expense.cost>)",
      "SELECT e.type, SUM(x.cost) FROM expense x JOIN budget b ON b.budget_id=x.link_to_budget JOIN event e ON e.event_id=b.link_to_event GROUP BY e.type",
      tables=("budget", "event"), group="<event.type>", meas=(("expense", "cost"),),
      links=(("expense", "link_to_budget", "budget", "budget_id"), ("budget", "link_to_event", "event", "event_id"))),
]
