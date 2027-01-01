"""BASE LINE walk: the started app through the owner's 8 steps on one invented contact centre (GitHub runner only).

connect > read > AI explains > admin confirms > layer saved > AI uses it > user gets the answer > update

    python scripts/web/base_walk.py sqlite|sqlserver OUTPUT-FOLDER [8b|4b|small] [contact|repairs]

repairs: the same walk on the repair business of base_walk_data/REPAIRS.md (a database file only) with the 40 questions
and SQL keys of scripts/bench/third_questions.json.
base.json also names what scripts/web/acceptance.py asks for, read only from what the app shows: the app commit, the
layer's time, the folded sections the walk opened itself, the time after a button and the scope of every number.

The company is scripts/fields/cc_a.py ("Larkspur Support", 32 linked tables), as a database file or as an SQL Server
database with the same rows (scripts/sqlserver/setup.ps1 first). What every table and column means stands in
base_walk_data/MEANINGS.md, written before the walk; the admin of the walk chooses from the screen and that list only.
The 20 questions are in base_walk_data/questions.json: development material, never in application code. Every true
answer is SQL run here on an untouched copy, apart from the app. Way to the app: real_flow.py / real_live.py.
Exit 0 = the walk ran to its end and every question was judged (app faults are in the results, not in the exit code).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]

import real_flow as rf  # noqa: E402
import real_live as rl  # noqa: E402
import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402
from autorag.engine.config import get_message  # noqa: E402
from scripts.fields import base as fields_base  # noqa: E402
from scripts.fields import cc_a, sets  # noqa: E402

QUESTIONS = json.loads((HERE / "base_walk_data" / "questions.json").read_text(encoding="utf-8"))
QUEUES = [q[1] for q in cc_a.QUEUES]
ADDED = ("offered", "answered", "abandoned", "abandoned_short", "answered_in_sl", "talk_sec", "hold_sec", "wrap_sec",
         "wait_sec", "handled", "available_sec", "forecast_calls", "required_agents", "planned_minutes", "critical_fail")
AVERAGED = ("forecast_aht_sec", "score_pct", "csat", "nps")  # MEANINGS.md, "How the numbers combine"
NOT_PRIVATE = ("queue_name", "team", "evaluator_is_not_listed")  # MEANINGS.md: names of queues and teams, not of persons
MONTH_WORDS = "January February March April May June July August September October November December".split()
NOVEMBER = "How many calls did we get in November 2026?"
NOVEMBER_SQL = "SELECT SUM(offered) FROM {acd:2026_11} a"
# the source cards and the shown numbers of one answer, as they stand on the page (closed sections included)
SHOWN = """a => ({
  cards: [...a.querySelectorAll('dl.source-card')].map(d => Object.fromEntries([...d.querySelectorAll(':scope > div')]
    .map(r => [r.querySelector('dt').textContent.trim(), r.querySelector('dd').textContent.trim()]))),
  values: [...a.querySelectorAll('.answer-text .number-value, table.answer-table td')].map(v => v.textContent.trim())
})"""
SIGNS = {"\u2260": "!=", "\u2264": "<=", "\u2265": ">=", "<": "<", ">": ">"}  # catalogue.COMPARISONS, as shown
CLICKS = """(() => {
  const tell = kind => window.walkDid && window.walkDid(kind);
  // a section the walk opened itself counts only when something inside it is used, once per page visit
  const used = t => { const own = t.closest('summary');
    for (let d = t.closest('details'); d; d = d.parentElement && d.parentElement.closest('details'))
      if (d.dataset.walkOpened && !d.dataset.walkUsed && !(own && own.parentElement === d)) { d.dataset.walkUsed = '1'; tell('sections'); } };
  addEventListener('input', e => used(e.target), true);
  addEventListener('change', e => used(e.target), true);
  addEventListener('click', e => { if (e.isTrusted && e.target.closest('a,button,input,select,textarea,summary,label')) used(e.target); }, true);
  addEventListener('click', e => { if (e.isTrusted && e.target.closest('a,button,input[type=checkbox],input[type=radio],summary,label')) tell('click'); }, true);
  addEventListener('change', e => { const t = e.target; if (t.tagName === 'SELECT') tell('click');
    else if (t.tagName === 'TEXTAREA' || (t.tagName === 'INPUT' && !['checkbox','radio','hidden'].includes(t.type))) tell('typed'); }, true);
})()"""


# ---- judging -------------------------------------------------------------------------------------------------------------
def clean(text: str) -> str:
    """The figure text without dates and years, so that what stays are figures."""
    month = "(?:" + "|".join(m[:3] for m in MONTH_WORDS) + ")[a-z]*"
    text = re.sub(rf"\b\d{{1,2}} {month}( \d{{4}})?\b|\b{month} \d{{1,2}}(?:, \d{{4}})?\b|\b{month} \d{{4}}\b", " ", text)
    text = re.sub(r"\b\d{4}-\d{2}(?:-\d{2})?\b|(?<![\d,.])(?:19|20)\d\d(?![\d,.])", " ", text)
    return text


def figures(text: str) -> list[Decimal]:
    return [Decimal(n.replace(",", "")) for n in rs.numbers_in(clean(text))]


def near(shown: str, want: float) -> bool:
    """The true value at the precision the page shows it."""
    value = Decimal(shown.replace(",", ""))
    step = Decimal(1).scaleb(value.as_tuple().exponent)
    return abs(value - Decimal(str(want))) <= step / 2 if Decimal(str(want)) % 1 else value == Decimal(str(want))


def has(text: str, want: float) -> bool:
    found = rs.numbers_in(clean(text))
    if 1900 <= want <= 2099:  # a true count that looks like a year
        found = rs.numbers_in(text)
    if any(near(n, want) for n in found):
        return True
    return any(int(m) * 60 + int(s) == round(want) for m, s in re.findall(r"\b(\d{1,2}):(\d{2})\b", text))


def right(kind: str, figure: str, truth: list, names: tuple = (QUEUES,)) -> bool:
    """`names`: the groups of names a top answer chooses from. More than one truth row of a top answer = a tie."""
    if not figure:
        return False
    if kind == "value":
        return has(figure, truth[0][0][0])
    if kind == "both":
        return all(has(figure, rows[0][0]) for rows in truth)
    if kind == "groups":
        flat = figure.replace(",", "")
        return all(any(near(n, v) for n in re.findall(rf"{re.escape(label)}\b[^\d]{{0,30}}(\d+(?:\.\d+)?)", flat))
                   for label, v in truth[0])
    if kind == "top":
        winners, value = [row[0] for row in truth[0]], truth[0][0][1]
        pool = next((group for group in names if winners[0] in group), [])
        others = [n for n in pool if n not in winners and n in figure]
        rest = figure
        for name_ in pool:  # a name may itself hold a number ("Yard 05"): it is no figure
            rest = rest.replace(name_, " ")
        return any(w in figure for w in winners) and not others and (not figures(rest) or has(rest, value))
    if kind == "topday":  # a day, or a month written as 2019-06
        day, value = truth[0][0]
        month = len(day) == 7
        d = dt.date.fromisoformat(day + "-01" if month else day)
        name = MONTH_WORDS[d.month - 1]
        forms = (day, f"{name} {d.year}", f"{name[:3]} {d.year}") if month else \
            (day, f"{d.day} {name[:3]}", f"{d.day} {name}", f"{name} {d.day}", f"{name[:3]} {d.day}",
             d.strftime("%d.%m.%Y"), d.strftime("%d/%m/%Y"))
        others = [x for x in re.findall(r"\d{4}-\d{2}" if month else r"\d{4}-\d{2}-\d{2}", figure) if x != day]
        return any(f in figure for f in forms) and not others and (not figures(figure) or has(figure, value))
    return False


def verdict(kind: str, got: dict, truth: list, names: tuple = (QUEUES,)) -> str:
    """right | wrong | refused. A figure that is not the true one is wrong, whatever stands beside it."""
    if got["refused"]:
        return "refused"
    if right(kind, got["figure"], truth, names):
        return "right"
    return "wrong" if figures(got["figure"]) else "refused"


# ---- what the app says about its own answer ------------------------------------------------------------------------------
def scope_of(shown: dict) -> list[dict]:
    """The scope acceptance.py compares, one leg for each source card that names a figure. Read only from the page: a part
    the app does not name, or that cannot be read, is left out. The app names no split, so none is ever written."""
    values = [re.fullmatch(r"-?[\d,]+(?:\.\d+)?(%)?(?: (?!\()(.+?))?(?: \(-?[\d:]+\))?", v) for v in shown["values"]]
    units = {("percent" if m[1] else m[2]) if m else None for m in values}
    unit = units.pop() if len(units) == 1 else None
    legs = []
    for card in shown["cards"]:
        if rs.text("UI-SOURCE-FIGURE") not in card:
            continue
        leg: dict = {"figure": card[rs.text("UI-SOURCE-FIGURE")]}
        period = card.get(rs.text("UI-PERIOD"), "")
        days = re.match(r"(\d{1,2} \w{3} \d{4}) - (\d{1,2} \w{3} \d{4})", period)
        if period.startswith(get_message("MSG-SEM-13")):  # "all dates"
            leg["period"] = None
        elif days:
            first, last = (dt.datetime.strptime(d, "%d %b %Y").date() for d in days.groups())
            leg["period"] = [first.isoformat(), (last + dt.timedelta(days=1)).isoformat()]
        filters = filters_of(card.get(rs.text("UI-SOURCE-FILTERS"), ""))
        if filters is not None:
            leg["filters"] = filters
        if unit:
            leg["unit"] = unit
        legs.append(leg)
    return legs


def filters_of(said: str) -> dict | None:
    """"town is Alderby, hours > 5" as {column: [values]}; None = not readable as a whole."""
    if said in (get_message("MSG-SEM-12"), rs.text("UI-SOURCE-NO-FILTERS")):
        return {}
    word = rs.text("UI-SOURCE-FILTER-IS").split("{name}")[1].split("{value}")[0]  # " is "
    found: dict = {}
    for part in said.split(", "):
        compared = re.fullmatch(r"(.+?) ([\u2260\u2264\u2265<>]) (-?\d+(?:\.\d+)?)", part)
        if compared:
            number = float(compared[3]) if "." in compared[3] else int(compared[3])
            found.setdefault(compared[1], []).append([SIGNS[compared[2]], number])
        elif part.count(word) == 1:
            column, value = part.split(word)
            found.setdefault(column, []).append(value)
        else:
            return None
    return found


def layer_of(said: str) -> str:
    """The knowledge layer an answer says it read ("" = it names none): the only mark of the layer the app shows."""
    before, after = rs.text("CAT-NOTE-READ-LAYER").split("{time}")
    found = re.search(re.escape(before) + "(.+?)" + re.escape(after), said)
    return found[1] if found else ""


# ---- the two companies of the walk -------------------------------------------------------------------------------------
def repair_questions() -> list[dict]:
    """The 40 questions with their SQL keys, each with the way it is judged (base_walk_data/repairs.json)."""
    rows = json.loads((HERE.parents[1] / "scripts" / "bench" / "third_questions.json").read_text(encoding="utf-8"))
    how = json.loads((HERE / "base_walk_data" / "repairs.json").read_text(encoding="utf-8"))
    found = []
    for row in rows:
        ident, key = row["id"], row["sql"]
        kind = {"refuse": "cannot", "ask": "vague"}.get(key) or how["kinds"].get(ident, "value")
        sql = [] if kind in ("cannot", "vague") else key.split(" UNION ALL ") if kind == "both" else [key]
        if ident in how["percent"]:  # the key is a part of one, the app shows percent
            sql = [re.sub(r"(AVG\([^)]*\))", r"100.0 * \1", s, count=1) for s in sql]
        if kind in ("top", "topday"):  # every row that shares the first place, not one of them by chance
            sql = [f"SELECT c1, c2 FROM (SELECT *, RANK() OVER (ORDER BY c2 DESC) AS place FROM (WITH k(c1, c2) AS "
                   f"({s.removesuffix(' LIMIT 1')}) SELECT c1, c2 FROM k)) WHERE place = 1" for s in sql]
        found.append({"id": ident, "kind": kind, "question": row["sentence"], "sql": sql})
    return found


def repair_data(path: Path) -> None:
    from autorag.tests.test_confirm_way import _make

    path.unlink(missing_ok=True)
    _make(path)


def business(name: str) -> dict:
    """Everything the walk needs to know of one company; the steps and the pages are the same for both."""
    if name == "contact":
        return {"name": name, "tables": lambda: list(sets.generate("cc_a")), "keys": cc_a.KEYS, "questions": QUESTIONS,
                "fill": lambda path: fields_base.write_sqlite(path, sets.generate("cc_a")),
                "names": lambda _sql: (QUEUES,), "date": "call_date", "added": ADDED, "averaged": AVERAGED,
                "not_private": NOT_PRIVATE, "known": (NOVEMBER, NOVEMBER_SQL), "meant": ("offered", "November 2026"),
                "asked": (NOVEMBER, NOVEMBER_SQL), "picture": "q03", "outage": "q03", "column": "queues",
                "more": lambda count: (
                    "INSERT INTO acd_2026_11 (interval_date, interval_start, queue_id, offered, answered, abandoned, "
                    "abandoned_short, answered_in_sl, talk_sec, hold_sec, wrap_sec, wait_sec, sl_pct, aht) VALUES "
                    f"('2026-11-30', '23:30', 1, {count}, {count}, 0, 0, {count}, {count * 200}, 0, {count * 30}, "
                    f"{count * 10}, 100.0, '03:50')")}
    if name != "repairs":
        raise ValueError(f"no such company: {name}")
    jobs = "SELECT COUNT(*) FROM jobs WHERE strftime('%Y', opened) = '{}'"
    return {"name": name, "tables": lambda: ["workshops", "jobs", "fittings"],
            "keys": {"workshops": "workshop_id", "jobs": "job_id"}, "questions": repair_questions(), "fill": repair_data,
            "names": lambda sql: tuple([r[0] for r in sql(f"SELECT DISTINCT {column} FROM workshops")]
                                       for column in ("town", "workshop_name")),
            "date": "opened", "added": ("hours", "pieces"), "averaged": (),
            "not_private": ("workshop_name", "town", "state"),
            # the admin's own number is asked in words and about a year that none of the 40 questions asks alone
            "known": ("How many repair jobs were there in 2018?", jobs.format(2018)), "meant": ("job", "2018"),
            "asked": ("How many repair jobs did we open in 2019?", jobs.format(2019)),
            "picture": "r01", "outage": "r01", "column": "workshops",
            "more": lambda count: (
                "INSERT INTO jobs (job_id, workshop_id, state, opened, hours) WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL "
                f"SELECT i + 1 FROM n WHERE i < {count}) SELECT (SELECT MAX(job_id) FROM jobs) + i, 1, 'Finished', "
                "'2019-12-01', 1 FROM n")}


class Base(rl.Live):
    def __init__(self, out: Path, size: str, source: str, company: str = "contact") -> None:
        super().__init__(out, size, source)
        self.confirm = False  # the settings as they are delivered
        self.business = business(company)
        self.company, self.company_tables = cc_a, self.business["tables"]()
        self.counts = {"click": 0, "typed": 0, "sections": 0, "opened": 0}
        self.line: list[dict] = []
        self.transcript: list[str] = []
        self.results: dict = {"source": source, "model": size, "steps": self.line, "admin_questions": 0, "rounds": {},
                              "update": [], "notes": [], "company": company}
        head = subprocess.run(["git", "-C", str(HERE.parents[1]), "rev-parse", "HEAD"], capture_output=True, text=True)
        if head.returncode == 0:
            self.results["commit"] = head.stdout.strip()
        self.pictures = out / "pictures"
        self.pictures.mkdir(parents=True, exist_ok=True)

    # ---- counting -----------------------------------------------------------------------------------------------------
    def new_page(self):
        page = super().new_page()
        who = "admin" if self.admin is None else "user"
        page.context.expose_binding("walkDid", lambda _s, kind: who == "admin" and self.counts.__setitem__(kind, self.counts[kind] + 1))
        page.context.add_init_script(CLICKS)
        if who == "admin":
            self.count_sections(page)
        return page

    def count_sections(self, page) -> None:
        """Every place of the walk (and of the ways it inherits) that opens all folded sections at once is seen here: the
        sections it opens are marked, CLICKS counts those that are then used."""
        open_all = page.eval_on_selector_all

        def counted(selector, *rest):
            if selector == "details":
                self.counts["opened"] += page.locator("details:not([open])").count()
                open_all("details:not([open])", "els => els.forEach(e => e.dataset.walkOpened = '1')")
            return open_all(selector, *rest)

        page.eval_on_selector_all = counted

    @contextlib.contextmanager
    def step(self, number: str, name: str):
        before, began, reds, asked = dict(self.counts), time.monotonic(), len(self.red()), self.results["admin_questions"]
        print(f"STEP {number} {name}", flush=True)
        try:
            yield
        finally:
            entry = {"step": number, "name": name, "failed": self.red()[reds:], "clicks": self.counts["click"] - before["click"],
                     "typed": self.counts["typed"] - before["typed"],
                     "sections_opened": self.counts["sections"] - before["sections"],
                     "sections_opened_unused": self.counts["opened"] - before["opened"]
                     - (self.counts["sections"] - before["sections"]),
                    "questions": self.results["admin_questions"] - asked,
                     "minutes": round((time.monotonic() - began) / 60, 1)}
            self.line.append(entry)
            print("STEPRESULT " + json.dumps(entry), flush=True)
            self.save()

    def red(self) -> list[str]:
        return [s["step"] for s in self.run.steps if not s["works"]]

    def picture(self, name: str, page=None) -> None:
        with contextlib.suppress(Exception):
            (page or self.admin).screenshot(path=str(self.pictures / f"{name}.png"), full_page=True)

    def save(self) -> None:
        (self.out / "base.json").write_text(rs.redact(json.dumps(self.results, indent=1, default=str)), encoding="utf-8")
        (self.out / "admin-transcript.txt").write_text(rs.redact("\n\n".join(self.transcript)), encoding="utf-8")

    # ---- the source and the truth ----------------------------------------------------------------------------------------
    def install(self) -> None:
        rf.Flow.install(self)  # the START file, the packs, the model
        self.business["fill"](self.database)
        self.tables = len(self.company_tables)
        self.truth = self.work / "truth.sqlite"
        shutil.copyfile(self.database, self.truth)
        if self.source == "sqlserver":
            rl.TYPES["REAL"] = "FLOAT"
            self.load_server()

    def truth_rows(self, statement: str) -> list[tuple]:
        def months(found: re.Match) -> str:
            used = [m for m in cc_a.MONTHS if m.startswith(found[1])]
            return "(" + " UNION ALL ".join(f"SELECT * FROM acd_{m}" for m in used) + ")"

        return self.sql(re.sub(r"\{acd:([\d_]+)\}", months, statement))

    def both(self, statement: str, server: str | None = None) -> None:
        """One change in the source and in the untouched copy."""
        with contextlib.closing(sqlite3.connect(self.truth)) as db, db:
            db.execute(statement)
        if self.source == "sqlserver":
            self.sqlsrv._admin((server or statement) + ";", rl.DATABASE)  # noqa: SLF001
        else:
            self.change(statement)

    # ---- the admin's answers: screen + MEANINGS.md ------------------------------------------------------------------------
    def decide(self, title: str, said: str, choices: list[tuple[str, str]]) -> str:
        values = [v for v, _ in choices]
        named = [t for t in self.company_tables if re.search(rf"\b{t}\b", said)]
        start = lambda key: title.startswith(rs.text(key).split("\n")[0].split("{")[0])  # noqa: E731
        column = re.match(r'Can "([^"]+)" tell', title)
        if column and "no" in values:  # the own number of a line, by the list
            return "yes" if named and all(self.business["keys"].get(t) == column[1] for t in named) else "no"
        if "out" in values and "belongs" in values:
            return "belongs" if named and all(t.startswith("acd_") for t in named) else "out"
        if start("BUILD-Q-RENAME") and "no" in values:
            return "no"  # different column names mean different figures
        if start("BUILD-Q-DATE"):
            for value, label in choices:
                if self.business["date"] in label or self.business["date"] in value:
                    return value
        for wanted in ("same", "both"):  # no unit changed, no line replaces another
            if wanted in values:
                return wanted
        return next((v for v in values if v != "other"), values[0])

    def answer_questions(self) -> None:
        page = self.admin
        seen: list[str] = []
        review = "input[name=question_id], form[action='/admin/build-review/rows']"
        while page.locator(review).count() and len(seen) < self.most_questions:
            article = page.locator("main article").first
            said = article.inner_text() if article.count() else page.locator("main").inner_text()
            if page.locator("form[action='/admin/build-review/rows']").count():
                def choose(ident, title, text, values):
                    if ident in seen:
                        raise RuntimeError(f"the same question came again: {title[:150]}")
                    seen.append(ident)
                    self.results["admin_questions"] += 1
                    picked = self.decide(title, title + " " + text, [(v, v) for v in values])
                    self.transcript.append(f"Q{len(seen)} (row) {title}\n{text}\nchoices {values} -> {picked}")
                    return picked

                wb.answer_rows(page, choose)
                self.press(page, "form[action='/admin/build-review/rows'] button[name=save]", 120_000)
                continue
            ident = page.locator("input[name=question_id]").first.get_attribute("value")
            title = " ".join(page.locator("main article h2").first.inner_text().split())
            if ident in seen:
                raise RuntimeError(f"the same question came again: {title[:150]}")
            seen.append(ident)
            choices = [(b.get_attribute("value") or "", " ".join(b.inner_text().split()))
                       for b in page.locator("button[name=choice]").all()]
            if not self.published and (len(seen) == 1 or page.locator("input[name^='include:']").count()):
                self.picture("4-admin-confirms")  # the list with ticks, where the Build shows one
            if page.locator("input[name^='include:']").count():
                self.transcript.append(f"Q{len(seen)} (list, all ticked kept) {title}\n{said}")
                self.press(page, self.button(page, "BUILD-REVIEW-BATCH-CONFIRM"), 120_000)
            else:
                picked = self.decide(title, said, choices)
                self.transcript.append(f"Q{len(seen)} {title}\n{said}\nchoices {choices} -> {picked}")
                self.press(page, f"button[name=choice][value='{picked}']", 120_000)
            print(f"ADMINQ {len(seen)} {title[:200]}", flush=True)
            self.results["admin_questions"] += 1
            if page.locator("input[name=confirmed]").count():
                self.press(page, self.button(page, "BUILD-REVIEW-CONFIRM"), 120_000)

    def open_zone_label(self) -> None:
        """The data page's own decisions ("please choose"), by the list: what is added up, what is averaged, and names the
        app closed that are not private. Columns the list does not cover stay as the app left them."""
        page, card = self.admin, "form[action='/admin/data/column']"
        done: list[str] = []
        chosen: list[str] = []
        for _ in range(80):
            self.go(page, "/admin/data")
            page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
            for form in page.locator(card).all():
                subject = form.locator("input[name=subject]").get_attribute("value") or ""
                column = subject.split(".")[-1]
                choice = form.locator("select[name=choice]")
                if subject in done or not choice.count():
                    continue
                now = choice.input_value()
                want = "sum" if column in self.business["added"] else "avg" if column in self.business["averaged"] else \
                    "use" if column in self.business["not_private"] and now == "hidden" else ""
                if not want or now == want or not choice.locator(f"option[value='{want}']").count():
                    continue
                done.append(subject)
                choice.select_option(want)
                chosen.append(f"{subject}: {now or 'nothing'} -> {want}")
                self.press(page, form.locator("button[type=submit]"), 120_000)
                break
            else:
                break
        self.results["notes"].append(f"column decisions by the admin ({len(chosen)}): {chosen}")
        print("COLUMNS " + "; ".join(chosen), flush=True)

    def publish_figures(self) -> None:
        page = self.admin
        finish = self.button(page, "BUILD-REVIEW-FINISH")
        if finish.count():
            self.press(page, finish, rf.SLOW)
        said = " ".join(page.locator("main").inner_text().split())
        self.transcript.append("READY PAGE\n" + said)
        print("READY PAGE " + said[:900], flush=True)
        if not self.button(page, "BUILD-REVIEW-PUBLISH").count():
            self.why_no_figures()
            raise RuntimeError("nothing can be published: " + said[:600])
        for box in page.locator("input[name=without]").all():
            box.check()
        self.press(page, self.button(page, "BUILD-REVIEW-PUBLISH"), rf.SLOW)
        said = " ".join(page.locator("main").inner_text().split())
        self.published = self.ok("step 5: the layer is published", rs.text("BUILD-REVIEW-PUBLISHED") in said, said[:400])
        used = re.search(r"(\d+) of (\d+) tables are used", said)
        self.results["notes"].append(f"tables used: {used[0] if used else 'not said'}")
        self.picture("5-layer-saved")

    def users(self) -> None:
        page = self.admin
        self.go(page, "/admin/users")
        own = page.locator("tr#my-account td").nth(1).inner_text().split(",")[0].strip()
        self.press(page, self.rights_form(own).locator("button[name=all_source]").first)
        self.go(page, "/admin/users")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.fill("form[action='/admin/roles/create'] input[name=role]", rs.ROLE)
        self.press(page, "form[action='/admin/roles/create'] button")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.fill("form[action='/admin/users/create'] input[name=username]", rs.PLAIN_USER)
        page.select_option("form[action='/admin/users/create'] select[name=role]", rs.ROLE)
        page.fill("form[action='/admin/users/create'] input[name=temporary_password]", self.passwords["first"])
        self.press(page, "form[action='/admin/users/create'] button")
        form = self.rights_form(rs.ROLE)
        everything = form.locator("button[name=all_source]")
        if everything.count():
            self.press(page, everything.first)
        else:
            for box in form.locator("input[type=checkbox][name^='r:']").all():
                box.check()
            self.press(page, form.locator("button[type=submit]"))
        self.boxes = [b.get_attribute("name") for b in
                      self.rights_form(rs.ROLE).locator("input[type=checkbox][name^='r:']:checked").all()]
        self.ok("step 5: the user may read the tables", bool(self.boxes), f"{len(self.boxes)} ticked")

    def check_and_publish_app(self) -> None:
        page = self.admin
        with self.part("check the connection"):
            self.go(page, "/admin/setup/check")
            self.press(page, "form[action='/admin/setup/check'] button", rf.SLOW)
            said = " ".join(page.get_by_role("status").all_inner_texts())
            self.ok("step 6: the check says the connection works", rs.text("UI-FLOW-CONNECTION-WORKS") in said, said)
        with self.part("a number you know"):
            question, statement = self.business["known"]
            known = self.truth_rows(statement)[0][0]
            self.go(page, "/admin/setup/check")
            page.fill("#setup-question", question)
            page.fill("#known-number", str(known))
            page.fill("#known-unit", "count")
            self.press(page, "form[action='/admin/setup/own-number'] button:not([name=reading_question])", rf.SLOW)
            offered = page.locator("input[name=reading_question]")
            if offered.count():
                labels = [offered.nth(n).get_attribute("value") or "" for n in range(offered.count())]
                self.transcript.append("OWN NUMBER readings offered: " + " | ".join(labels))
                thing, when = self.business["meant"]
                meant = [n for n, v in enumerate(labels) if thing in v.lower() and when in v and not v.startswith("No")]
                if meant:  # the reading that says what the admin's own number counts
                    offered.nth(meant[0]).check()
                    self.press(page, "form[action='/admin/setup/own-number'] button", rf.SLOW)
            said = page.locator("main").inner_text()
            self.picture("6-ai-uses-the-layer")
            self.ok("step 6: the own number is the same", rs.text("UI-FLOW-NUMBER-SAME") in said and has(said, known),
                    f"own={known} page={said[:500]}")
        with self.part("publish the app"):
            self.step_update()
            self.step_publish()

    # ---- the questions --------------------------------------------------------------------------------------------------
    def ask_one(self, spec: dict, label: str) -> dict:
        """The person asks; where asked back, presses the first button. Judged at once and after that click."""
        kind = spec["kind"]
        truth = [self.truth_rows(s) for s in spec["sql"]]
        got = self.put(spec["question"], not spec.get("follow"))
        buttons, first = got["choices"], got
        entry = {"id": spec["id"], "kind": kind, "round": label, "question": spec["question"],
                 "truth": [[list(r) for r in rows] for rows in truth], "seconds": got["seconds"], "buttons": buttons}
        names = self.business["names"](self.truth_rows) if kind == "top" else (QUEUES,)
        judge = (lambda g: "wrong" if not g["refused"] and figures(g["figure"]) else "refused") \
            if kind in ("cannot", "vague") else (lambda g: verdict(kind, g, truth, names))
        entry["at_once"] = "asked" if buttons else judge(first)
        entry["said"] = rs.redact(got["said"])[:900]
        entry["figure"] = " ".join(got["figure"].split())[:400]
        entry["after"] = ""
        article, said = self.user.locator("#answer article").last, got["said"]
        if buttons:
            began = time.monotonic()
            self.send(lambda: self.user.locator("#answer article").last.locator(".choices button").filter(
                has_text=buttons[0]).first.click())
            entry["seconds_after"] = round(time.monotonic() - began, 1)
            article = self.user.locator("#answer article").last
            after = {"refused": bool(article.locator(".message-id code").count()),
                     "figure": "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())}
            entry["after"] = judge(after)
            entry["figure"] = " ".join(after["figure"].split())[:400]
            said = " ".join(article.inner_text().split())
            entry["said_after"] = rs.redact(said)[:900]
        legs = scope_of(article.evaluate(SHOWN))
        if legs:
            entry["scope"] = legs
        if layer_of(said):
            self.results.setdefault("layer_version", layer_of(said))
        if spec["id"] == self.business["picture"] and label in ("off", "on"):  # the user's answer as it stands, for the owner's picture
            with contextlib.suppress(Exception):
                self.user.locator("#answer article").last.screenshot(path=str(self.pictures / f"7-user-gets-the-answer-{label}.png"))
        print(f"ASK {label} {spec['id']} at_once={entry['at_once']} after={entry['after']} {entry['seconds']}s "
              f"truth={str(entry['truth'])[:160]} | {spec['question']} -> {entry.get('said_after') or entry['said']}"[:900], flush=True)
        return entry

    def twenty(self, label: str) -> None:
        found = self.results["rounds"].setdefault(label, [])
        questions = self.business["questions"]
        for spec in questions:
            with self.part(f"{label} {spec['id']}"):
                found.append(self.ask_one(spec, label))
                self.save()
        self.ok(f"{label}: all {len(questions)} questions judged", len(found) == len(questions), f"{len(found)}")
        live = label == "on" and self.source == "sqlserver"
        note = rl.LIVE if live else rl.NOT_LIVE if label == "on" else rl.LAYER
        bare = [e["id"] for e in found if "right" in (e["at_once"], e["after"]) and e["kind"] not in ("cannot", "vague")
                and note not in (e.get("said_after") or e["said"])]
        self.ok(f"{label}: every right figure says '{note}'", not bare, ", ".join(bare))

    def ready(self) -> None:
        self.stop()
        self.start()
        began = time.monotonic()
        self.both_sign_in()
        while True:
            got = self.put(self.business["known"][0], True)
            log = (rf.DATA / "app.log").read_text(encoding="utf-8", errors="replace")
            if (not got["without_ai_note"] and "PLAN-MODEL time call=warm" in log) or time.monotonic() - began > 900:
                break
            time.sleep(10)
        self.run.timing["ai_ready_seconds_after_start"] = round(time.monotonic() - began, 1)

    def stopped_source(self) -> None:
        spec = next(q for q in self.business["questions"] if q["id"] == self.business["outage"])
        if self.source == "sqlserver":
            self.sqlsrv._admin(f"ALTER DATABASE [{rl.DATABASE}] SET OFFLINE WITH ROLLBACK IMMEDIATE;")  # noqa: SLF001
        else:
            self.database.rename(self.database.with_suffix(".away"))
        try:
            lost = self.ask_one(spec, "on-source-off")
            self.results["rounds"]["on-source-off"] = [lost]
            self.picture("7b-source-off", self.user)
            said = lost.get("said_after") or lost["said"]
            if self.source == "sqlserver":
                self.ok("switch on, source off: a message and no number",
                        "right" not in (lost["at_once"], lost["after"]) and not figures(lost["figure"]), said)
            else:  # a database file cannot be read live: the page has to say so
                self.ok("switch on, file gone: the answer says it cannot be read live",
                        rl.NOT_LIVE in said or not figures(lost["figure"]), said)
        finally:
            if self.source == "sqlserver":
                self.sqlsrv._admin(f"ALTER DATABASE [{rl.DATABASE}] SET ONLINE;")  # noqa: SLF001
            else:
                self.database.with_suffix(".away").rename(self.database)

    def answers(self) -> None:
        with self.part("wait for the AI"):
            self.ready()
        with self.part("the twenty, switch off"):
            self.twenty("off")
        with self.part("switch on"):
            self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
            self.switch(True, "40-on")
        with self.part("the twenty, switch on"):
            self.twenty("on")
        with self.part("source switched off while on"):
            self.stopped_source()
        with self.part("switch off"):
            self.switch(False, "43-off")

    # ---- update ---------------------------------------------------------------------------------------------------------
    def more_rows(self, count: int) -> None:
        self.both(self.business["more"](count))

    def changed_figure(self, label: str) -> None:
        question, statement = self.business["asked"]
        entry = self.ask_one({"id": "u", "kind": "value", "question": question, "sql": [statement]}, label)
        row = self.results["update"][-1]
        row["answer"] = entry
        self.ok(f"{label}: the new figure is right", "right" in (entry["at_once"], entry["after"]),
                f"at once {entry['at_once']}, after {entry['after']}: {entry.get('said_after') or entry['said']}")

    def update_now(self, name: str, limit: float = 900.0) -> list[str]:
        return super().update_now(name, limit)  # reading 150,000 rows of an SQL Server takes more than two minutes

    def waiting(self, row: list[str]) -> bool:
        return bool(row) and row[0] == rs.text("UI-ADMIN-UPDATE-WAITING-ANSWER")

    def answer_waiting(self, label: str, row: list[str]) -> list[str]:
        """The update stopped with a question: the admin answers what the page shows until no question is open (rows
        that are gone, then the Build's own questions); the row of the last run."""
        page = self.admin
        for turn in range(1, 5):
            self.update_page()
            said = " ".join(page.locator("main").inner_text().split())
            self.transcript.append(f"UPDATE WAITS ({label}, {turn}) {said[:2000]}")
            if turn == 1:
                self.picture(f"8-update-waits-{label}")
            gone = page.locator("form[action='/admin/update/missing'] button")
            if gone.count():  # no row was deleted by the walk's change, only a column added and filled
                self.ok(f"{label}: no question about rows that were not deleted", False,
                        said[said.find("Were these"):][:300])
                before = self.rows()
                page.select_option("select[name=choice]", "deleted")  # the copy follows the source as it is now
                self.press(page, gone, 120_000)
                row = self.wait_row(before, f"8-{label}-after-{turn}", 900)
            elif page.locator(f"main a[href='{rf.REVIEW}']").count():
                asked = self.results["admin_questions"]
                self.press(page, f"main a[href='{rf.REVIEW}']", 60_000)
                self.answer_questions()
                for key in ("BUILD-REVIEW-FINISH", "BUILD-REVIEW-PUBLISH"):
                    button = self.button(page, key)
                    if button.count():
                        for box in page.locator("input[name=without]").all():
                            box.check()
                        self.press(page, button, rf.SLOW)
                print(f"UPDATE QUESTIONS answered {self.results['admin_questions'] - asked}", flush=True)
                row = self.update_now(f"8-{label}-after-{turn}")
            else:
                break
            if not self.waiting(row):
                break
        return row

    def scheduled(self, label: str, days: list[int] | None) -> None:
        """Set a due time about two minutes ahead (all days, or only the given weekday) and wait for the run."""
        page = self.admin
        now = dt.datetime.now()
        due = (now + dt.timedelta(minutes=2)).replace(second=0, microsecond=0)
        self.update_page()
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.select_option("#schedule-kind", index=0)
        page.fill("#daily-time", due.strftime("%H:%M"))
        for at, box in enumerate(page.locator("form[action='/admin/update/schedule'] input[type=checkbox]").all()):
            box.check() if days is None or at in days else box.uncheck()
        self.press(page, "form[action='/admin/update/schedule'] button:not([name=reset])")
        self.update_page()
        before = self.rows()
        row = self.wait_row(before, label, (due - dt.datetime.now()).total_seconds() + 420)
        self.results["update"].append({"how": label, "row": row, "due": due.strftime("%a %H:%M")})
        self.picture(f"8-update-{label}")
        by_itself = bool(row) and row[2] == rs.text("UI-ADMIN-UPDATE-TRIGGER-DAILY")
        self.ok(f"{label}: the update runs by itself", by_itself and self.succeeded(row), " | ".join(row) or "no run")
        if self.waiting(row):
            self.results["update"][-1]["row_after_answer"] = self.answer_waiting(label, row)

    def updates(self) -> None:
        page = self.admin
        self.sign_in(page, rs.ADMIN_USER, self.passwords["admin"])
        with self.part("update now"):
            self.more_rows(5000)
            table = self.business["column"]
            self.both(f"ALTER TABLE {table} ADD COLUMN site_name TEXT", f"ALTER TABLE dbo.{table} ADD site_name NVARCHAR(100)")
            self.both(f"UPDATE {table} SET site_name = 'Harbour'")
            row = self.update_now("8-update-now", 900)
            entry = {"how": "now", "row": row}
            self.results["update"].append(entry)
            self.picture("8-update")
            if self.waiting(row):
                row = entry["row_after_answer"] = self.answer_waiting("now", row)
            said = self.update_page()
            waits = rs.text("UI-UPDATE-HELD-COLUMNS").split("{")[0].strip() in said and "site_name" in said
            entry["new_column_says"] = waits
            self.ok("a new column waits for the admin", waits, " ".join(said.split())[-600:])
            self.ok("update now ends with a successful run", self.succeeded(row), " | ".join(row) or "no run")
            self.changed_figure("update-now")
        with self.part("daily"):
            self.more_rows(700)
            self.scheduled("daily", None)
            self.changed_figure("update-daily")
        with self.part("weekly"):
            self.sign_in(page, rs.ADMIN_USER, self.passwords["admin"])
            self.more_rows(300)
            self.scheduled("weekly", [dt.datetime.now().weekday()])
            self.changed_figure("update-weekly")

    # ---- the walk -------------------------------------------------------------------------------------------------------
    def walk(self) -> None:
        with self.step("0", "sign in, choose the AI, switch the new Build on"):
            with self.part("start and first password"):
                self.start()
                self.first_password()
            with self.part("choose the AI"):
                self.step_ai()
            with self.part("new Build on"):
                self.new_way()
        with self.step("1", "connect"):
            with self.part("connect"):
                (rl.Live.step_data if self.source == "sqlserver" else rf.Flow.step_data)(self)
                self.picture("1-connect")
        with self.step("2", "read"):
            with self.part("read"):
                self.press_build()
                self.picture("2-read")
                state = self.wait_build("22-build-first", 7200)
                self.ok("step 2: the Build ends ready", state == "ready", f"{state} after {self.run.timing['22-build-first']} s")
        with self.step("3", "AI explains"):
            with self.part("AI explains"):
                self.go(self.admin, "/admin/data")
                self.transcript.append("DATA PAGE\n" + self.admin.locator("main").inner_text())
                self.press(self.admin, f"main a[href='{rf.REVIEW}']", 60_000)
                self.picture("3-ai-explains")
                self.ok("step 3: the app shows what it asks or understood", self.admin.locator("main article").count() > 0)
        with self.step("4", "admin confirms"):
            with self.part("admin confirms"):
                self.answer_questions()
        with self.step("5", "layer saved"):
            with self.part("publish the figures"):
                self.publish_figures()
            if self.published:
                with self.part("confirm data"):
                    self.confirm_figures()
                    self.transcript.append("DATA PAGE AFTER\n" + self.admin.locator("main").inner_text())
                with self.part("users and rights"):
                    self.users()
                with self.part("user sign-in"):
                    self.user_sign_in()
        if not self.published:
            self.results["notes"].append("NOT REACHED: steps 6-8, nothing was published")
            return
        with self.step("6", "AI uses the layer"):
            self.check_and_publish_app()
        with self.step("7", "user gets the answer (switch off and on)"):
            self.answers()
        with self.step("8", "update: now, daily, weekly"):
            self.updates()

    def go_base(self) -> int:
        from playwright.sync_api import sync_playwright

        done = False
        try:
            self.install()
            with sync_playwright() as pw:
                self.browser = pw.chromium.launch()
                self.admin = self.new_page()
                self.user = self.new_page()
                self.walk()
                done = True
                self.browser.close()
        except Exception as exc:  # noqa: BLE001
            self.run.crashed("run", exc)
        finally:
            with contextlib.suppress(Exception):
                self.stop()
            log = rf.DATA / "app.log"
            text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
            (self.out / "server.log").write_text(rs.redact(text), encoding="utf-8")
            for line in [ln for ln in rs.redact(text).splitlines() if re.search(r"Traceback|Error|reason=|ai_no_reply", ln)][-40:]:
                print("APP LOG " + line[:500], flush=True)
            self.ok("the browser asked only 127.0.0.1", not self.run.external, ", ".join(sorted(set(self.run.external))))
            self.run.write()
            self.summary()
            self.save()
        asked = len(self.business["questions"])
        complete = done and all(len(self.results["rounds"].get(k, [])) == asked for k in ("off", "on")) \
            and len([u for u in self.results["update"] if "answer" in u]) == 3
        print(f"RESULT base {self.source} {'COMPLETE' if complete else 'INCOMPLETE'} failed={len(self.red())}", flush=True)
        return 0 if complete else 1

    def summary(self) -> None:
        for label, found in self.results["rounds"].items():
            once = {k: sum(e["at_once"] == k for e in found) for k in ("right", "wrong", "refused", "asked")}
            after = {k: sum(e["after"] == k for e in found) for k in ("right", "wrong", "refused")}
            self.results.setdefault("totals", {})[label] = {"at_once": once, "after_click": after, "asked_of": len(found)}
            print(f"TOTAL {self.source} {label} at_once={once} after_click={after} of {len(found)}", flush=True)
        for entry in self.line:
            print("TABLE | {step} {name} | {works} | {clicks} clicks, {typed} typed | {questions} questions | {minutes} min".format(
                works="yes" if not entry["failed"] else "no: " + "; ".join(entry["failed"])[:200], **entry), flush=True)
        for name in self.red():
            print("RED " + name, flush=True)


if __name__ == "__main__":
    size, company = (sys.argv[3:] + ["8b", "contact"][len(sys.argv[3:]):] + [""])[:2]
    if len(sys.argv) not in (3, 4, 5) or sys.argv[1] not in ("sqlite", "sqlserver") or company not in ("contact", "repairs") \
            or (company == "repairs" and sys.argv[1] != "sqlite"):
        raise SystemExit("usage: base_walk.py sqlite|sqlserver output-folder [8b|4b|small] [contact|repairs (sqlite)]")
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raise SystemExit(Base(out_dir, size, sys.argv[1], company).go_base())
