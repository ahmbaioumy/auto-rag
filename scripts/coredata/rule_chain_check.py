"""GitHub runner only: the RULES chain from report workbooks to compared figures, on SQL Server, invented data.

Two unlike topics (a contact centre month report, a library's loans). The database gives the saved figures (the report
"as it was run"); the workbooks carry the macros, the period cells and those figures, six of them altered. Then:
read -> bind to a confirmed layer made from the real packages -> holes answered -> every completely understood measure
calculated by the app (its notation, its engine, a copy of the data) -> compared with the saved figure.
Writes <out>/report.txt. Exit 1 when a planted thing is not found and named, or a figure is wrongly "same".
"""
from __future__ import annotations

import datetime as dt
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver"), str(REPO / "scripts" / "bench")]

import sqlsrv  # noqa: E402
import notation_check  # noqa: E402
import runner  # noqa: E402

from autorag.engine import rule_chain as chain  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine import sql_notation  # noqa: E402
from autorag.engine.rule_bind import bind_rule  # noqa: E402
from autorag.engine.rule_contract import rules_payload  # noqa: E402
from autorag.engine.rule_vba_file import extract_vba  # noqa: E402
from autorag.engine.source_package import Grain, Presence, Rights, Version  # noqa: E402
from autorag.engine.topic_group import (CanonicalColumn, CorrectionRule, GroupCard, IdentityRule, Mapping,  # noqa: E402
                                        Member, group_hash, validate_group)
from autorag.tests import rule_project_files as made  # noqa: E402
from autorag.tests.topic_support import HASH, decision  # noqa: E402
from scripts.coredata.check_copy import Lab  # noqa: E402

DATABASE = "rulechain"
FROM, UNTIL = "2026-05-01", "2026-06-01"
PRIVATE = ("CallerPhone", "CustomerEmail", "MemberEmail")
LINES: list[str] = []
WRONG: list[str] = []


def say(text: str) -> None:
    LINES.append(text)
    print(text.encode("ascii", "backslashreplace").decode("ascii"), flush=True)


def check(good: bool, text: str) -> None:
    if not good:
        WRONG.append(text)
        say("WRONG " + text)


# ----- the invented data ---------------------------------------------------------------------------------------------

TABLES = {
    ("dbo", "Agents"): (("AgentId", "int NOT NULL PRIMARY KEY"), ("Team", "nvarchar(40) NOT NULL")),
    ("dbo", "Calls"): (("CallId", "int NOT NULL PRIMARY KEY"), ("CallDate", "date NOT NULL"),
                       ("QueueName", "nvarchar(40) NOT NULL"), ("Channel", "nvarchar(20) NOT NULL"),
                       ("AgentId", "int NOT NULL REFERENCES dbo.Agents(AgentId)"), ("IsAnswered", "int NOT NULL"),
                       ("WaitSeconds", "int NOT NULL"), ("TalkSeconds", "int NOT NULL"),
                       ("HoldSeconds", "int NOT NULL"), ("Transferred", "int NOT NULL"),
                       ("CallerPhone", "nvarchar(30) NOT NULL"), ("CustomerEmail", "nvarchar(80) NOT NULL")),
    ("dbo", "Loans"): (("LoanId", "int NOT NULL PRIMARY KEY"), ("LoanDate", "date NOT NULL"),
                       ("BranchName", "nvarchar(40) NOT NULL"), ("ItemType", "nvarchar(20) NOT NULL"),
                       ("DaysOut", "int NOT NULL"), ("Fine", "decimal(8,2) NOT NULL"), ("Renewed", "int NOT NULL"),
                       ("WasReturned", "int NOT NULL"), ("MemberEmail", "nvarchar(80) NOT NULL")),
    ("dbo", "Branch"): (("BranchId", "int NOT NULL PRIMARY KEY"), ("Town", "nvarchar(40) NOT NULL")),
    ("archive", "Branch"): (("BranchId", "int NOT NULL PRIMARY KEY"), ("Town", "nvarchar(40) NOT NULL")),
    ("sales", "Queue"): (("QueueId", "int NOT NULL PRIMARY KEY"), ("Title", "nvarchar(40) NOT NULL")),
    ("ops", "Queue"): (("QueueId", "int NOT NULL PRIMARY KEY"), ("Title", "nvarchar(40) NOT NULL")),
}


def data() -> dict[tuple[str, str], list[tuple]]:
    r = random.Random("rule-chain")

    def day() -> dt.date:
        return dt.date(2026, 4, 10) + dt.timedelta(days=r.randrange(0, 75))

    agents = [(i, ("Blue", "Green", "Red")[i % 3]) for i in range(1, 37)]  # 12 per team: no group under the app's smallest group of people
    calls = [(i, day(), r.choice(["Billing", "Orders", "Support", "Returns"]), r.choice(["Phone", "Chat", "Mail"]),
              r.randrange(1, 37), int(r.random() < 0.82), r.randrange(0, 90), r.randrange(20, 900), r.randrange(0, 120),
              int(r.random() < 0.12), f"+39 333 {r.randrange(1000000, 1400000)}",
              f"person{r.randrange(1, 900)}@example.org") for i in range(1, 1501)]
    loans = [(i, day(), r.choice(["Harbour", "Hill", "Market"]), r.choice(["Book", "Film", "Game", "Map"]),
              r.randrange(1, 45), Decimal(r.randrange(0, 900)) / 100, int(r.random() < 0.3), int(r.random() < 0.9),
              f"reader{r.randrange(1, 300)}@example.org") for i in range(1, 901)]
    small = [(1, "North"), (2, "South")]
    return {("dbo", "Agents"): agents, ("dbo", "Calls"): calls, ("dbo", "Loans"): loans, ("dbo", "Branch"): small,
            ("archive", "Branch"): small, ("sales", "Queue"): small, ("ops", "Queue"): small}


def literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, dt.date):
        return f"'{value.isoformat()}'"
    if isinstance(value, str):
        return "N'" + value.replace("'", "''") + "'"
    return str(value)


def make_database(rows) -> None:
    loader, reader = sqlsrv.LOADER, sqlsrv.READER
    for name in (loader, reader):
        sqlsrv._admin(f"IF SUSER_ID('{name}') IS NULL CREATE LOGIN {name} WITH PASSWORD='{sqlsrv.PASSWORDS[name]}', "
                      "CHECK_POLICY=OFF;")
    sqlsrv._admin(f"CREATE DATABASE [{DATABASE}]")
    sqlsrv._admin(f"CREATE USER {loader} FOR LOGIN {loader};\nALTER ROLE db_owner ADD MEMBER {loader};\n"
                  f"CREATE USER {reader} FOR LOGIN {reader};\nALTER ROLE db_datareader ADD MEMBER {reader};", DATABASE)
    with sqlsrv.connect(DATABASE) as conn, conn.cursor() as cur:
        for schema in ("archive", "sales", "ops"):
            cur.execute(f"CREATE SCHEMA [{schema}]")
        for (schema, table), columns in TABLES.items():
            cur.execute(f"CREATE TABLE [{schema}].[{table}] ({', '.join(f'[{c}] {kind}' for c, kind in columns)})")
            found = rows[(schema, table)]
            for start in range(0, len(found), 500):
                values = ", ".join("(" + ", ".join(literal(v) for v in row) + ")" for row in found[start:start + 500])
                cur.execute(f"INSERT INTO [{schema}].[{table}] VALUES {values}")


def app_copy(path: Path, rows) -> None:
    """The copy the app calculates on: the three tables of the two topics."""
    kinds = {"int": "INTEGER", "date": "DATE", "nvarchar": "TEXT", "decimal": "REAL"}
    with closing(sqlite3.connect(path)) as conn:
        for name in ("Agents", "Calls", "Loans"):
            columns = []
            for index, (column, kind) in enumerate(TABLES[("dbo", name)]):
                text = f"{column} {kinds[kind.split('(')[0].split()[0]]}" + (" PRIMARY KEY" if index == 0 else " NOT NULL")
                if name == "Calls" and column == "AgentId":
                    text += " REFERENCES Agents(AgentId)"
                columns.append(text)
            conn.execute(f"CREATE TABLE {name} ({', '.join(columns)})")
            found = [tuple(v.isoformat() if isinstance(v, dt.date) else float(v) if isinstance(v, Decimal) else v
                           for v in row) for row in rows[("dbo", name)]]
            conn.executemany(f"INSERT INTO {name} VALUES ({', '.join('?' * len(columns))})", found)
        conn.commit()


def query(cur, text: str) -> tuple[list[str], list[tuple]]:
    cur.execute(text)
    return [item[0] for item in cur.description], [tuple(row) for row in cur.fetchall()]


# ----- the report ----------------------------------------------------------------------------------------------------

def dated(column: str) -> str:
    return f"{column} >= '{{B1}}' AND {column} < '{{B2}}'"


def share(column: str) -> str:
    return f"SUM(CASE WHEN {column} = 1 THEN 1 ELSE 0 END) * 1.0 / COUNT(*)"


CONTACT = {
    "ByQueue": ("SELECT QueueName, COUNT(*) AS Offered, SUM(CASE WHEN IsAnswered = 1 THEN 1 ELSE 0 END) AS Answered, "
                "COUNT(CASE WHEN IsAnswered = 0 THEN 1 END) AS Abandoned, AVG(WaitSeconds) AS AvgWait, "
                "SUM(TalkSeconds) AS TalkTotal, MAX(WaitSeconds) AS LongestWait, MIN(TalkSeconds) AS ShortestTalk, "
                f"{share('IsAnswered')} AS AnswerShare, COUNT(DISTINCT AgentId) AS AgentsUsed, "
                "AVG(CAST(HoldSeconds AS float)) AS AvgHold",
                f" FROM dbo.Calls WHERE {dated('CallDate')} GROUP BY QueueName"),
    "ByChannel": ("SELECT Channel, COUNT(*) AS Contacts, SUM(IsAnswered) AS ContactsAnswered, "
                  "AVG(CAST(TalkSeconds AS float)) AS AvgTalk, SUM(Transferred) AS TransferredCalls, "
                  "SUM(Transferred) * 1.0 / COUNT(*) AS TransferShare, SUM(WaitSeconds) AS WaitTotal",
                  f" FROM dbo.Calls WHERE {dated('CallDate')} GROUP BY Channel"),
    "Totals": ("SELECT COUNT(*) AS MonthCalls, SUM(IsAnswered) AS MonthAnswered, SUM(TalkSeconds) AS MonthTalkTime, "
               "SUM(HoldSeconds) AS MonthHold, MAX(TalkSeconds) AS MonthLongestTalk",
               f" FROM dbo.Calls WHERE {dated('CallDate')}"),
    "ByTeam": ("SELECT a.Team, COUNT(*) AS TeamCalls, SUM(c.TalkSeconds) AS TeamTalk",
               f" FROM dbo.Calls c JOIN dbo.Agents a ON c.AgentId = a.AgentId WHERE {dated('c.CallDate')} "
               "GROUP BY a.Team"),
}
LIBRARY = {
    "ByBranch": ("SELECT BranchName, COUNT(*) AS LoanCount, SUM(WasReturned) AS ReturnedLoans, SUM(Fine) AS FineTotal, "
                 "AVG(Fine) AS FineAverage, MAX(Fine) AS FineHighest, MAX(DaysOut) AS LongestLoan, "
                 f"COUNT(CASE WHEN Renewed = 1 THEN 1 END) AS RenewedCount, {share('WasReturned')} AS ReturnShare",
                 f" FROM dbo.Loans WHERE {dated('LoanDate')} GROUP BY BranchName"),
    "ByItem": ("SELECT ItemType, COUNT(*) AS ItemLoans, SUM(DaysOut) AS ItemDays, "
               "AVG(CAST(DaysOut AS float)) AS ItemAvgDays, MIN(DaysOut) AS ItemShortest, "
               "COUNT(DISTINCT BranchName) AS ItemBranches, "
               "SUM(CASE WHEN DaysOut > 21 THEN 1 ELSE 0 END) AS LateLoans",
               f" FROM dbo.Loans WHERE {dated('LoanDate')} GROUP BY ItemType"),
}
# planted: workbook, sheet, row, column name, what is added to the saved figure
ALTERED = (("contact.xlsm", "ByQueue", 2, "Offered", 1), ("contact.xlsm", "ByQueue", 3, "AvgWait", 1),
           ("contact.xlsm", "ByQueue", 2, "AnswerShare", 0.01), ("library.xlsm", "ByBranch", 2, "FineTotal", 0.01),
           ("library.xlsm", "ByBranch", 3, "LongestLoan", -1), ("library.xlsm", "ByItem", 2, "LateLoans", 2))
MISSING = {"SurveyAnswers": "SELECT COUNT(*) AS Surveys FROM dbo.SurveyAnswers",
           "Callbacks": "SELECT COUNT(*) AS CallbackCount FROM dbo.Callbacks",
           "Reservations": "SELECT COUNT(*) AS ReservationCount FROM dbo.Reservations",
           "Suppliers": "SELECT COUNT(*) AS SupplierCount FROM dbo.Suppliers"}
UNCLEAR = {"Queue": "SELECT COUNT(*) AS QueueRows FROM Queue", "Branch": "SELECT COUNT(*) AS BranchRows FROM Branch",
           "Agent": "SELECT COUNT(*) AS AgentRows FROM dbo.Agent"}
CLOSED = {"CallerPhone": "SELECT COUNT(DISTINCT CallerPhone) AS UniqueCallers FROM dbo.Calls",
          "CustomerEmail": "SELECT CustomerEmail, COUNT(*) AS Mails FROM dbo.Calls GROUP BY CustomerEmail",
          "MemberEmail": "SELECT COUNT(DISTINCT MemberEmail) AS Members FROM dbo.Loans"}
SERVICE = "SELECT QueueName, COUNT(CASE WHEN WaitSeconds <= {limit} THEN 1 END) AS WithinTarget"


def sub(name: str, sheet: str, head: str, tail: str = "") -> str:
    """One macro that sends one query and writes the result to its sheet."""
    for cell in ("B1", "B2"):
        tail = tail.replace("{" + cell + "}", f'" & Sheets("Setup").Range("{cell}").Value & "')
    lines = [f"Sub {name}()", "    Dim sql As String"]
    pieces = [head[i:i + 80] for i in range(0, len(head), 80)]
    lines.append(f'    sql = "{pieces[0]}"')
    lines += [f'    sql = sql & "{piece}"' for piece in pieces[1:]]
    if tail:
        lines.append(f'    sql = sql & "{tail}"')
    lines += ["    Set rs = cn.Execute(sql)", f'    Sheets("{sheet}").Range("A2").CopyFromRecordset rs', "End Sub", ""]
    return "\n".join(lines)


def modules(topic: str) -> dict[str, str]:
    reports = CONTACT if topic == "contact" else LIBRARY
    found = {"Reports": "".join(sub(f"Load{sheet}", sheet, head, tail) for sheet, (head, tail) in reports.items())}
    if topic == "contact":
        tail = f" FROM dbo.Calls WHERE {dated('CallDate')} GROUP BY QueueName"
        found["ServiceA"] = sub("ServiceForManagers", "Service", SERVICE.format(limit=20), tail)
        found["ServiceB"] = sub("ServiceForClient", "Service", SERVICE.format(limit=30), tail)
        found["Extras"] = "".join(sub(f"Extra{number}", "Extra", text) for number, text in enumerate(
            [*MISSING.values(), *UNCLEAR.values(), *CLOSED.values()], 1))
        found["Cleanup"] = ('Sub CleanUp()\n    cn.Execute "DELETE FROM dbo.Calls"\n'
                            '    Shell "cmd /c del C:\\reports\\*.xlsx"\nEnd Sub\n')
    return found


FORMATS = {"AnswerShare": "0.0%", "TransferShare": "0.0%", "ReturnShare": "0.0%", "AvgHold": "0.00", "AvgTalk": "0.00",
           "ItemAvgDays": "0.00", "FineTotal": "0.00", "FineAverage": "0.00", "FineHighest": "0.00",
           "MonthTalkTime": "[h]:mm:ss", "TeamTalk": "#,##0"}


def workbook(cur, topic: str) -> bytes:
    from openpyxl import Workbook

    name = f"{topic}.xlsm"
    book = Workbook()
    setup = book.active
    setup.title = "Setup"
    for row, (label, day) in enumerate((("From", FROM), ("Until", UNTIL)), 1):
        setup.cell(row, 1, label)
        setup.cell(row, 2, dt.datetime.fromisoformat(day)).number_format = "yyyy-mm-dd"
    for title, (head, tail) in (CONTACT if topic == "contact" else LIBRARY).items():
        sheet = book.create_sheet(title)
        columns, rows = query(cur, (head + tail).replace("{B1}", FROM).replace("{B2}", UNTIL))
        sheet.append(columns)
        for number, row in enumerate(sorted(rows, key=lambda r: str(r[0])), 2):
            for at, (column, value) in enumerate(zip(columns, row), 1):
                if isinstance(value, Decimal):
                    value = float(value)
                shown = FORMATS.get(column, "0" if isinstance(value, int) else None)
                if column == "MonthTalkTime":
                    value = value / 86400
                for source, altered, at_row, at_column, added in ALTERED:
                    if (source, altered, at_row, at_column) == (name, title, number, column):
                        value = value + added
                cell = sheet.cell(number, at, value)
                if shown:
                    cell.number_format = shown
    summary = book.create_sheet("Summary")
    summary["A1"] = "Check"
    summary["B1"] = "=SUM(ByQueue!B2:B5)" if topic == "contact" else "=SUM(ByBranch!B2:B4)"
    return made.xlsm(made.vba_project(modules(topic)), book)


# ----- the confirmed layer --------------------------------------------------------------------------------------------

def confirmed_layer(packages) -> GroupCard:
    """The administrator's Yes to every table and column of the packages, written by hand."""
    members, columns, mappings, owners = [], [], [], {}
    for package in packages:
        table = package.payload.table.id
        members.append(Member(table_id=table, source_id=package.source_id, schema_hash=package.payload.schema_hash,
                              content_hash=package.content_fingerprint, period_start=None, period_end=None,
                              period_meaning="all days", state="approved", decision=decision()))
        for column in package.payload.columns:
            key = column.resource.id
            columns.append(CanonicalColumn(id=key, name=column.resource.name, type=column.type,
                                           meaning=column.resource.name, unit=None, aliases=(), decision=decision()))
            mappings.append(Mapping(id=f"m-{key}", table_id=table, source_column_id=key, canonical_column_id=key,
                                    effective_from=None, effective_to=None, cast="identity", scale="1", offset="0",
                                    codes=(), unknown_code="block", decision=decision()))
            owners[key] = table
    presence = tuple(Presence(table_id=member.table_id, canonical_column_id=key,
                              source_column_id=key if owner == member.table_id else None,
                              state="present" if owner == member.table_id else "absent", decision_id="d")
                     for member in members for key, owner in owners.items())
    group = GroupCard(
        format=Version(major=1, minor=0), id="group-report", revision=1, name="Report layer", members=tuple(members),
        columns=tuple(columns), mappings=tuple(mappings), presence=presence,
        grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(), period_column_id=None,
                    decision=decision("unknown")),
        identity=IdentityRule(canonical_key_ids=(), namespace="table", decision=decision("unknown")),
        correction=CorrectionRule(mode="none", order_column_ids=(), table_priority=(), direction="descending",
                                  ties="block", decision=decision()),
        links=(), rights=Rights(policy_id="p", revision=HASH, resource_ids=(), row_scope_id="rows",
                                allowed_roles=("analyst",), deny_roles=(), admin_only=False),
        dependencies=(), decision=decision(), content_hash=HASH)
    group = group.model_copy(update={"content_hash": group_hash(group)})
    validate_group(group, packages)
    return group


# ----- the app's own calculation ---------------------------------------------------------------------------------------

class NotCalculated(Exception):
    pass


def personal(column: str) -> bool:
    """The app's own word on a column of the table of agents: does it wait for the admin as a person's?"""
    return gm.is_personal(column, gm.Settings.read(ConfigService()), "Agents")


class App:
    def __init__(self, path: Path):
        self.path = path
        self.bench = runner.Bench(path, {}, ai_on=False)
        import world as cat_world  # on the path once the bench is made

        cat_world.confirm(self.bench.w, everything=True)
        self.bench.reload()

    def part(self, table: str):
        def values(text: str) -> dict:
            engine = self.bench.engine
            engine._tls.catalogue = None  # noqa: SLF001
            card = notation_check._relation(engine, engine.catalogue_now(), self.bench.user, self.path,  # noqa: SLF001
                                            table, self.bench.w.model().link_states)
            plain = text.replace("[dbo].", "").replace("dbo.", "")
            translated = sql_notation.translate(plain, card, max_chars=len(plain))
            if not translated.accepted:
                if translated.refusal.code == "unknown_name":
                    say(f"closed in the app's copy? Agents.Team {personal('Team')}, Agents.TeamName {personal('TeamName')}")
                    say("card columns: " + " ".join(sorted(c.id for c in card.columns)))
                    say("card links: " + " ".join(f"{k.child_relation}.{k.child_column}>{k.parent_relation}.{k.parent_column}"
                                                  for k in card.links))
                raise NotCalculated(f"notation {translated.refusal.code}: {plain}")
            rows, _, refusal = notation_check._calculate(engine, self.bench.user, translated.plan,  # noqa: SLF001
                                                         translated.joins)
            if refusal:
                raise NotCalculated(f"engine {refusal}: {plain}")
            return {tuple(str(v).strip().casefold() for v in row[:-1]): row[-1] for row in rows}

        return values


# ----- the chain -------------------------------------------------------------------------------------------------------

def libreoffice(root: Path, content: bytes) -> None:
    """The same workbook saved again by another program, when the machine has one."""
    program = shutil.which("soffice") or next(
        (str(p) for p in Path("C:/Program Files").glob("LibreOffice*/program/soffice.exe")), None)
    if not program:
        say("another program: LibreOffice is not on this machine; only our own workbook writer is proven")
        return
    source = root / "contact.xlsm"
    source.write_bytes(content)
    subprocess.run([program, "--headless", "--convert-to", "xls:MS Excel 97", "--outdir", str(root / "lo"),
                    str(source)], check=True, timeout=300, capture_output=True)
    ours = sorted(q.text for q in extract_vba(content, "contact.xlsm").queries)
    theirs = sorted(q.text for q in extract_vba((root / "lo" / "contact.xls").read_bytes(), "contact.xls").queries)
    check(ours == theirs, f"the file saved by LibreOffice gives other queries: {len(ours)} and {len(theirs)}")
    say(f"another program: LibreOffice saved the workbook again, {len(theirs)} queries read, same texts: {ours == theirs}")


def figure(app: App, content: bytes, measure, place) -> tuple[str, list[str], int]:
    table = measure.form.tables[0]["name"].split(".")[-1].strip("[]")
    try:
        calculated = chain.calculate(measure.form, app.part(table))
    except NotCalculated as refusal:
        say(f"not calculated {measure.name}: {refusal}")
        return "not_calculated", [], 0
    except Exception:  # noqa: BLE001 - named, never a number
        say(f"not calculated {measure.name}: {traceback.format_exc()[-900:]}")
        return "not_calculated", [], 0
    result, count = chain.compare(content, measure, place, calculated)
    if result.status != "same_in_all":
        say(f"{measure.name}: {result.status} {result.reasons} "
            f"{[(d.place, str(d.saved), str(d.calculated)) for d in result.differences[:4]]}")
    return result.status, [d.place for d in result.differences], count


def run(root: Path) -> None:
    rows = data()
    make_database(rows)
    conn = sqlsrv.connect(DATABASE)
    cur = conn.cursor()

    def counted() -> dict:
        return {key: query(cur, f"SELECT COUNT(*) FROM [{key[0]}].[{key[1]}]")[1][0][0] for key in TABLES}

    before = counted()
    books = {f"{topic}.xlsm": workbook(cur, topic) for topic in ("contact", "library")}
    files = dict(books)
    files["locked.xlsm"] = made.xlsm(made.vba_project({"Module1": "Sub A()\nEnd Sub\n"}, password=True))
    files["broken.xlsx"] = b"PK\x03\x04 this is not a workbook"
    files["model.pbix"] = b"an export the app has no reader for"

    looked = Lab(root).look(DATABASE, lambda table, column: column not in PRIVATE)
    packages = looked["packages"]
    privacy = {c.resource.name: c.privacy for p in packages for c in p.payload.columns}
    check(all(privacy.get(name) not in (None, "public") for name in PRIVATE), f"a private column is public: {privacy}")
    say(f"for the app's owner: a column Agents.TeamName would wait for the admin as a person's name: {personal('TeamName')}")
    layer = confirmed_layer(packages)

    bundle = rules_payload(files)
    binding = bind_rule(bundle, layer, packages)
    questions = chain.hole_questions(binding)
    for question in questions:
        say(f"question: {question['source']} cell {question['name']} used as {question['kind']}, "
            f"says today {question['value']} ({question['value_state']})")
    answers = {(q["source"], q["name"]): q["value"] for q in questions if q["value"] is not None}
    found, others = chain.measures(bundle, binding, answers, chain.catalog_of(packages))
    for measure in found:
        say(f"  {measure.place.split(':')[0]} {measure.name or '-'}: {measure.state} {measure.reason} "
            f"{','.join(measure.names)}")
    for part in others:
        say(f"  other part {part.locator}: {part.state} {part.reason}")

    copy = root / "copy.sqlite"
    app_copy(copy, rows)
    app = App(copy)
    understood = [m for m in found if m.state == chain.UNDERSTOOD]
    status: dict[str, tuple[str, list[str]]] = {}
    figures = 0
    for source, content in books.items():
        wanted = [m for m in understood if m.place.startswith(source)]
        places = chain.saved_places(content, wanted)
        for number, measure in enumerate(wanted):
            if isinstance(places[number], str):
                status[measure.name] = (places[number], [])
                say(f"{measure.name}: {places[number]}")
                continue
            got, where, count = figure(app, content, measure, places[number])
            status[measure.name] = (got, where)
            figures += count

    # what was planted
    planted = {name for _, _, _, name, _ in ALTERED}
    for source, title, row, name, _ in ALTERED:
        got, where = status.get(name, ("never compared", []))
        check(got == "differs" and len(where) == 1 and where[0].endswith(str(row)),
              f"altered figure {source} {title} {name} row {row}: {got} {where}")
    compared = [name for name, (got, _) in status.items() if got in ("same_in_all", "differs")]
    for name, (got, where) in status.items():
        check(got != "differs" or name in planted, f"{name} differs although nothing was altered: {where}")
    check(len(compared) >= 30, f"only {len(compared)} measures calculated and compared")
    for wanted_name, state in (*((n, "not_in_your_data") for n in MISSING), *((n, "needs_answer") for n in UNCLEAR)):
        hits = [m for m in found if wanted_name in {name.split(".")[-1] for name in m.names}]
        check(bool(hits) and all(m.state == state for m in hits),
              f"{wanted_name}: expected {state}, got {[(m.name, m.state, m.names) for m in hits]}")
    closed = [m for m in found if m.state == "closed"]
    check(len(closed) == 3 and not any(m.name or m.form or m.names for m in closed), f"private rules: {closed}")
    unreadable = {u.locator.split(":")[0].split("/")[0] for u in others if u.reason == "part_of_the_report_unreadable"}
    check({"locked.xlsm", "broken.xlsx", "model.pbix"} <= unreadable, f"unreadable parts named: {sorted(unreadable)}")
    check([c.measure_name for c in binding.conflicts] == ["withintarget"]
          and len(binding.conflicts[0].sides) == 2, f"contradiction: {binding.conflicts}")
    check("WithinTarget" not in status, "a contradicting measure was calculated")
    check(before == counted(), f"the data changed: {before}")
    said = repr([(s.plain_words, s.calculation_evidence) for c in binding.conflicts for s in c.sides])
    check(not any(name.casefold() in said.casefold() for name in PRIVATE), "a private name is in a question")

    say(f"measures found {len(found)}, completely understood {len(understood)}, calculated and compared {len(compared)} "
        f"({figures} saved figures), same {sum(1 for n in compared if status[n][0] == 'same_in_all')}, "
        f"differs {sum(1 for n in compared if status[n][0] == 'differs')}")
    say(f"states: {dict(Counter(m.state for m in found))}")
    app.bench.close()
    conn.close()
    libreoffice(root, books["contact.xlsm"])


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        try:
            run(Path(temporary))
        except Exception:  # noqa: BLE001
            check(False, traceback.format_exc()[-4000:])
    say(f"wrong: {len(WRONG)}")
    for item in WRONG:
        say("  " + item[:600])
    (out / "report.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return 1 if WRONG else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "out")))
