"""figexec proof: the 16 contact and 34 repair hand choices through the app's way, equal to the plain calculator of the
bench (`target80_figures.py` at ce87c5a5, given by FIGEXEC_BENCH; it stays the independent check) and to the key SQL.

Invented data only. The choices are typed by hand, no question is read by any code. The app's way: its own Build of the
database file, the admin's recommended and confirmed choices, the figures confirmed as the admin confirms them.

"contact": the 24 month lists are one list `acd`, as the published layer has them (a figure is about one list, so the
plain Build of 24 lists has none for a year). "contact-lookup": the same with lookup lines added to `queues`, so that the
app's rule for short columns does not hide the queue names; no number of the truth changes. Every refusal is printed with
its reason; no number may differ."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import traceback
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "catalog")]

import pytest  # noqa: E402

from autorag.engine import business_figures as bf  # noqa: E402
from autorag.engine import figure_choice as fc  # noqa: E402
from autorag.engine import figure_execution as fx  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine import knowledge_build as kb  # noqa: E402

BENCH = os.environ.get("FIGEXEC_BENCH", "")
SQL = os.environ.get("FIGEXEC_SQL", "") == "1"
pytestmark = pytest.mark.skipif(not BENCH, reason="FIGEXEC_BENCH: the folder with the bench's plain calculator")
TODAY = dt.date(2027, 1, 1)
LOOKUP_LINES = 200  # more than the app's smallest number of lines for a short column
KINDS = {"sum": bf.TOTAL, "ratio": bf.RATIO, "average": bf.AVERAGE, "count": bf.ROWS, "distinct": bf.DIFFERENT}
DATES = {"acd": "interval_date", "forecast": "forecast_date", "jobs": "opened"}


def _period(text: str) -> dict[str, Any]:
    """YYYY, YYYY-MM or YYYY-MM-DD as the typed period [from, until)."""
    bits = [int(b) for b in text.split("-")]
    first = dt.date(bits[0], bits[1] if len(bits) > 1 else 1, bits[2] if len(bits) > 2 else 1)
    if len(bits) == 1:
        until = dt.date(bits[0] + 1, 1, 1)
    elif len(bits) == 2:
        until = (first + dt.timedelta(days=32)).replace(day=1)
    else:
        until = first + dt.timedelta(days=1)
    return {"t": "period", "from": first.isoformat(), "until": until.isoformat(), "e": []}


def _between(first: str, until: str) -> dict[str, Any]:
    return {"t": "period", "from": first, "until": until, "e": []}


def _f(column: str, op: str, *values: Any) -> tuple[str, str, str, list[Any]]:
    return ("filter", column, op, list(values))


def repair_choices() -> dict[str, dict[str, Any]]:
    """The 34 questions of third_questions.json that ask for a number, chosen by hand. Per question: the app's typed form
    as (figure, parts, compare) and the same in the plain calculator's form."""
    def one(figure: str, *, periods: tuple[str, ...] = (), split: str = "", rank: str = "",
            filters: tuple[tuple[str, str, Any], ...] = (), compare: str = "", share_of: str = "") -> dict[str, Any]:
        return {"figure": figure, "periods": list(periods), "split": split, "rank": rank, "compare": compare,
                "filters": [{"column": c, "op": o, "value": v} for c, o, v in filters], "share_of": share_of}

    return {
        "r01": one("jobs", periods=("2019",)),
        "r02": one("jobs", filters=(("state", "=", "Waiting"),)),
        "r03": one("jobs", periods=("2018",), filters=(("state", "=", "Cancelled"),)),
        "r04": one("job-hours", periods=("2019",)),
        "r05": one("average-job-hours"),
        "r06": one("workshops"),
        "r07": one("workshops", filters=(("town", "=", "Alderby"),)),
        "r08": one("jobs", filters=(("town", "=", "Brackwell"),)),
        "r09": one("job-hours", periods=("2018",), filters=(("town", "=", "Corvale"),)),
        "r10": one("jobs", periods=("2019-04",)),
        "r11": one("jobs", periods=("2018-01..2018-06",)),
        "r12": one("jobs", periods=("2018-05-05",)),
        "r13": one("jobs", split="town", rank="highest"),
        "r14": one("job-hours", periods=("2019",), split="workshop_name", rank="highest"),
        "r15": one("jobs", split="town"),
        "r16": one("jobs", split="state"),
        "r17": one("jobs", periods=("2018", "2019")),
        "r18": one("job-hours", periods=("2018-03", "2019-04")),
        "r19": one("job-share", periods=("2019",), filters=(("state", "=", "Cancelled"),), share_of="jobs"),
        "r20": one("job-share", filters=(("state", "=", "Finished"),), share_of="jobs"),
        "r21": one("job-share", split="town", rank="highest", filters=(("state", "=", "Cancelled"),), share_of="jobs"),
        "r22": one("pieces"),
        "r23": one("pieces", periods=("2018",)),
        "r24": one("jobs-with-fittings"),
        "r25": one("jobs", filters=(("hours", ">", "5"),)),
        "r26": one("longest-job"),
        "r27": one("average-job-hours", periods=("2018",), filters=(("state", "=", "Finished"),)),
        "r28": one("workshops-with-jobs", periods=("2018-03",), filters=(("state", "=", "Cancelled"),)),
        "r29": one("jobs", split="workshop_name", rank="highest"),
        "r30": one("fitting-lines", filters=(("state", "=", "Waiting"),)),
        "r31": one("jobs", filters=(("town", "=", "Alderby"), ("state", "=", "Waiting"))),
        "r32": one("job-hours"),
        "r33": one("job-hours", periods=("2019",), split="month", rank="highest"),
        "r34": one("pieces-per-job"),
    }


def _admin_decisions(world: Any) -> None:
    """The bench's admin (`target80_probe.admin_decisions`): queue and team names are no persons, "use" on the data
    page, through the page's own functions."""
    from autorag import app_main
    from autorag.engine import answer_model as am
    from autorag.tests import test_run_measures as trm

    page = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
    page.confirm(page.review("admin")["fingerprint"])
    snapshot = kb.read_structure(world.store, world.store.active_generation(), trm.SRC)
    for table in snapshot.tables:
        for column in table.columns:
            if column.name in ("queue_name", "team"):
                page._accept_column(f"{am.physical_name(snapshot.dialect, table.schema_name, table.name)}.{column.name}")  # noqa: SLF001
    for proposal in gm.list_proposals(world.model()):
        if proposal.column in ("queue_name", "team") and proposal.decision != "use":
            page.choose(proposal.subject, "use", by="admin", name="", words=(), time_column="")


def _specs(figures: list[dict], sources: dict[str, dict]) -> dict[str, bf.Spec]:
    specs = {}
    for figure in figures:
        if figure["kind"] not in KINDS:
            continue
        source = sources[figure["source"]]
        table = figure["source"]
        kind = KINDS[figure["kind"]]
        num, den = figure["num"], figure["den"]
        column = (figure["column"],) if figure["column"] else ()
        specs[figure["id"]] = bf.Spec(
            figure["name"], figure["meaning"], kind, table,
            add=tuple(c for c in num if not c.startswith("-")) if kind == bf.RATIO else column,
            subtract=tuple(c[1:] for c in num if c.startswith("-")),
            over_add=tuple(c for c in den if not c.startswith("-")),
            over_subtract=tuple(c[1:] for c in den if c.startswith("-")),
            unit=bf.PERCENT if figure["unit"] == "percent" else bf.NUMBER,
            date=DATES.get(table, "") if source["date"] else "",
            leave_out=tuple(figure["exclude"].items()), source=bf.ADMIN)
    return specs


class App:
    """The app's Build of one file with every column confirmed and the bench's figures confirmed as business figures."""

    def __init__(self, path: Path, figures: list[dict], sources: dict[str, dict], rebuild: bool = False) -> None:
        import world as cat_world

        self.world, auth = cat_world.start(path)
        cat_world.confirm(self.world, everything=True)
        _admin_decisions(self.world)
        cat_world.confirm(self.world, everything=True)  # the links of the columns that are open now
        if rebuild:  # what the bench did not do: one more Build after the admin's "use"
            print("HIDDEN before the second Build",
                  sorted(kb.read_hidden_names(self.world.store, self.world.store.active_generation())))
            self.world.build()
            cat_world.confirm(self.world, everything=True)
        for proposal in gm.list_proposals(self.world.model()):
            if proposal.column in ("queue_name", "queue_id", "team"):
                print("CARD", proposal.subject, proposal.kind, "decision:", proposal.decision or "-")
        for entry in self.world.model().entries:  # the evidence of what the app's Build offers of the queue names
            if entry.column in ("queue_name", "queue_id"):
                print("COLUMN", entry.id, entry.role, entry.operations)
        print("HIDDEN", sorted(kb.read_hidden_names(self.world.store, self.world.store.active_generation())))
        specs = _specs(figures, sources)
        records = bf.merge([], list(specs.values()))
        chosen = [r for record in records for r in bf.decide(records, record.ident, bf.APPROVED)]
        build = self.world.model()
        kb.save_confirmations(self.world.store, bf.confirmations_of(chosen, build, by="admin"))
        build = self.world.model()
        found = {f.id: f for f in bf.compile_figures(build, bf.stored_records(self.world.store), lambda key, **v: key)}
        self.figures = {name: found.get(spec.ident) for name, spec in specs.items()}
        self.engine = self.world.engine(auth)
        self.user = cat_world.USER

    def close(self) -> None:
        self.world.close()

    def blocked(self, name: str) -> str:
        figure = self.figures.get(name)
        if figure is None:
            return "no kind of business figure for it"
        if figure.state != bf.APPROVED or figure.metric is None:
            return f"the figure can not be confirmed: {figure.blocked or figure.state}"
        return ""

    def parts(self, name: str, choice: dict[str, Any], period: str) -> list[dict[str, Any]] | str:
        """The typed parts of one side; a column the app does not offer for this figure is the reason."""
        figure = self.figures[name]
        binding = fx.binding_of(self.engine, TODAY)

        def dimension(column: str) -> str:
            return next((d for d in figure.filter_ids if binding.dimensions.get(d, fc.Column("", "")).column == column), "")

        parts: list[dict[str, Any]] = []
        if ".." in period:
            first, last = period.split("..")
            parts.append(_between(_period(first)["from"], _period(last)["until"]))
        elif period:
            parts.append(_period(period))
        for item in choice.get("filters") or []:
            column, op = item["column"], item.get("op", "=")
            if op in ("=", "!="):
                found = dimension(column)
                if not found:
                    return f"the app does not offer the column {column} for this figure (hidden or not linked)"
                parts.append({"t": "filter", "dimension": found, "op": "in" if op == "=" else "not_in",
                              "values": [item["value"]], "e": []})
            else:
                parts.append({"t": "filter", "dimension": f"{figure.spec.table}.{column}", "op": op,
                              "values": [float(item["value"])], "e": []})
        split = choice.get("split") or ""
        if split:
            found = split if split in fc.TIME_SPLITS else dimension(split)
            if not found:
                return f"the app does not offer the column {split} for this figure (hidden or not linked)"
            parts.append({"t": "split", "dimensions": [found], "e": []})
        return parts

    def answer(self, choice: dict[str, Any]) -> tuple[list[tuple[tuple[str, ...], float]] | None, str]:
        """(rows, "") or (None, the reason of the refusal)."""
        share = choice.get("share_of") or ""
        periods = choice.get("periods") or [""]
        others = [(c["figure"], c["period"]) for c in choice.get("compare") or []]
        if len(periods) == 2:
            others = [(choice["figure"], periods[1])]
        name = share or choice["figure"]
        for figure in (name, *(f for f, _ in others)):
            if why := self.blocked(figure):
                return None, why
        main = self.parts(name, choice, periods[0])
        if isinstance(main, str):
            return None, main
        if choice.get("rank"):
            main.append({"t": "rank", "direction": "desc" if choice["rank"] == "highest" else "asc", "n": 1, "ties": "all",
                         "e": []})
        if share:  # the part as a percentage of all: the same figure without the condition on the state
            whole = self.parts(name, {**choice, "filters": []}, periods[0])
            main.append({"t": "compare", "op": "percent_of", "e": [],
                         "other": {"figure": self.figures[name].id, "e": [], "parts": whole}})
        for figure, period in others:
            other = self.parts(figure, choice, period)
            if isinstance(other, str):
                return None, other
            main.append({"t": "compare", "op": "values", "e": [],
                         "other": {"figure": self.figures[figure].id, "e": [], "parts": other}})
        typed = {"action": "answer", "figure": self.figures[name].id, "e": [], "parts": main}
        plan = fc.compile_choice(typed, [f for f in self.figures.values() if f is not None],
                                 fx.binding_of(self.engine, TODAY))
        if isinstance(plan, fc.Refusal):
            return None, f"{plan.message_id}: {plan.message}"
        result = fx.execute_rows(plan, self.user, self.engine)
        if result.answer.message_id:
            return None, f"{result.answer.message_id}: {result.answer.message}"
        return [(tuple(labels), float(value)) for labels, value in result.rows], ""


def _short(label: str) -> str:
    """The plain calculator writes a day, month or year as first..last."""
    found = re.fullmatch(r"(\d{4}-\d\d-\d\d)\.\.(\d{4}-\d\d-\d\d)", label)
    if not found:
        return label
    first, last = found[1], found[2]
    if first == last:
        return first
    if first[:7] == last[:7]:
        return first[:7]
    return first[:4] if first.endswith("01-01") and last.endswith("12-31") else label


def _differs(got: list[tuple[tuple[str, ...], float]], plain: list[dict], split: str) -> str:
    """"" when every number of the app stands beside the same thing of the plain calculator."""
    if split:  # a group, a day or a month: by its label
        want = sorted((_short(r["labels"].get(split) or r["labels"].get("period", "")), r["value"]) for r in plain)
        have = sorted((labels[0], value) for labels, value in got)
    else:  # one number, or the two sides in the order asked
        want = [("", r["value"]) for r in plain]
        have = [("", value) for _, value in got]
    same = len(want) == len(have) and all(
        a[0] == b[0] and abs(a[1] - b[1]) <= 1e-6 * max(1.0, abs(b[1])) for a, b in zip(have, want))
    return "" if same else f"app {have[:6]} plain {want[:6]}"


def _contact_file(folder: Path, lookup: bool) -> Path:
    from scripts.fields import base as fields_base
    from scripts.fields import sets

    tables = sets.generate("cc_a")
    months = sorted(name for name in tables if name.startswith("acd_"))
    merged = (tables[months[0]][0], [row for name in months for row in tables[name][1]])
    tables = {"acd": merged, **{name: found for name, found in tables.items() if not name.startswith("acd_")}}
    if lookup:
        ddl, rows = tables["queues"]
        extra = [(1000 + n, f"Unused line {n}", *rows[0][2:]) for n in range(LOOKUP_LINES)]
        tables["queues"] = (ddl, [*rows, *extra])
    path = (folder / ("lookup.sqlite" if lookup else "contact.sqlite")).resolve()
    fields_base.write_sqlite(path, tables)
    return path


@contextlib.contextmanager
def _bench():
    sys.path.insert(0, BENCH)
    try:
        import target80_figures as plain

        yield plain
    finally:
        sys.path.remove(BENCH)


def _report(name: str, lines: list[str], wrong: list[str], right: int) -> None:
    print(f"\nPROOF {name}: {right} right, {len(lines)} refused, {len(wrong)} wrong", flush=True)
    for line in [*(f"REFUSED {name} {x}" for x in lines), *(f"WRONG {name} {x}" for x in wrong)]:
        print(line, flush=True)


class LayerApp(App):
    """The same choices on the published layer of the app's own Build, and with `SQL` also read from the source."""

    def __init__(self, path: Path, folder: Path, figures: list[dict], sources: dict[str, dict]) -> None:
        from autorag.tests.figure_layer_world import USER, LayerWorld, Server

        self.world = LayerWorld(folder, path, _specs(figures, sources), server=Server(path) if SQL else None)
        self.figures, self.engine, self.user = self.world.figures, self.world.engine, USER


@contextlib.contextmanager
def _why_live(ident: str):
    """Print where a statement for the source was refused: the sentence on the page names only the kind of reason."""
    from unittest import mock

    from autorag.engine import live_contract

    given = live_contract.LiveRefusal.__init__

    def noted(self: Any, *args: Any) -> None:  # every live module raises this one class
        at = traceback.extract_stack(limit=3)[0]
        print("LIVEWHY", ident, args[0], at.name, at.lineno, flush=True)
        given(self, *args)

    with mock.patch.object(live_contract.LiveRefusal, "__init__", noted):
        yield


def _published(name: str, plain: Any, company: Any, path: Path, folder: Path, choices: dict[str, dict]) -> None:
    """Each choice from the layer, and with `SQL` from the source: the plain calculator's number or a reason."""
    app = LayerApp(path, folder, list(company.figures.values()), company.sources)
    wrong: list[str] = []
    try:
        for figure, found in app.figures.items():
            print("PUBLISHED FIGURE", name, figure, found and (found.state, found.blocked))
        for live in ((False, True) if SQL else (False,)):
            way = "live" if live else "layer"
            refused, right, before = [], 0, len(wrong)
            for ident, choice in choices.items():
                truth = plain.calculate(company, {**choice, "share_of": choice.get("share_of", "")})
                app.world.live_on = live
                with _why_live(ident):
                    got, why = app.answer(choice)
                app.world.live_on = False
                if got is None:
                    refused.append(f"{ident}: {why}")
                elif difference := _differs(got, truth["rows"], choice.get("split") or ""):
                    wrong.append(f"{way} {ident}: {difference}")
                else:
                    right += 1
            _report(f"{name}-published-{way}", refused, wrong[before:], right)
    finally:
        app.world.close()
    assert not wrong


def test_the_sixteen_contact_choices_on_the_published_layer(tmp_path):
    with _bench() as plain:
        from scripts.fields import base as fields_base
        from scripts.fields import sets

        original = (tmp_path / "monthly.sqlite").resolve()
        fields_base.write_sqlite(original, sets.generate("cc_a"))
        company = plain.Company("contact", original)
        choices = {item["id"]: item["choice"] for item in plain.read_data("hand_choices.json")}
        _published("contact", plain, company, _contact_file(tmp_path, False), tmp_path, choices)


def test_the_thirty_four_repair_choices_on_the_published_layer(tmp_path):
    from autorag.tests.test_confirm_way import _make

    with _bench() as plain:
        path = (tmp_path / "repairs.sqlite").resolve()
        _make(path)
        company = plain.Company("repairs", path)
        checked = {ident: {"action": "figure", **choice, "compare": []} for ident, choice in repair_choices().items()}
        _published("repairs", plain, company, path, tmp_path, checked)


@pytest.mark.parametrize("variant", ["contact", "contact-rebuilt", "contact-lookup"])
def test_the_sixteen_contact_choices(variant, tmp_path):
    with _bench() as plain:
        from scripts.fields import base as fields_base
        from scripts.fields import sets

        original = (tmp_path / "monthly.sqlite").resolve()
        fields_base.write_sqlite(original, sets.generate("cc_a"))
        company = plain.Company("contact", original)  # the truth is calculated on the monthly lists as they are
        hand = plain.read_data("hand_choices.json")
        app = App(_contact_file(tmp_path, variant == "contact-lookup"), list(company.figures.values()), company.sources,
                  rebuild=variant == "contact-rebuilt")
        refused, wrong, right = [], [], 0
        try:
            for item in hand:
                choice = item["choice"]
                assert not plain.check(company, choice), item["id"]
                truth = plain.calculate(company, choice)
                got, why = app.answer(choice)
                if got is None:
                    refused.append(f"{item['id']}: {why}")
                elif difference := _differs(got, truth["rows"], choice.get("split") or ""):
                    wrong.append(f"{item['id']}: {difference}")
                else:
                    right += 1
        finally:
            app.close()
    _report(variant, refused, wrong, right)
    assert not wrong
    assert len(hand) == 16


def test_the_thirty_four_repair_choices(tmp_path):
    from autorag.tests.test_confirm_way import _make

    with _bench() as plain:
        path = (tmp_path / "repairs.sqlite").resolve()
        _make(path)
        company = plain.Company("repairs", path)
        keys = {r["id"]: r["sql"] for r in json.loads((Path(BENCH) / "third_questions.json").read_text(encoding="utf-8"))}
        choices = repair_choices()
        assert sorted(choices) == sorted(i for i, sql in keys.items() if sql not in ("refuse", "ask"))
        app = App(path, list(company.figures.values()), company.sources)
        refused, wrong, right = [], [], 0
        try:
            with contextlib.closing(sqlite3.connect(path)) as db:
                for ident, choice in choices.items():
                    ranged = ".." in "".join(choice["periods"])
                    checked = {"action": "figure", **{k: v for k, v in choice.items() if k != "share_of"}, "compare": []}
                    assert not plain.check(company, checked), (ident, plain.check(company, checked))
                    truth = plain.calculate(company, checked)
                    # the hand choice itself against the key SQL: the numbers must be the key's
                    sql = keys[ident]
                    key = db.execute(sql.removesuffix(" LIMIT 1")).fetchall()
                    if sql.endswith(" LIMIT 1"):
                        key = [r for r in key if r[-1] == key[0][-1]]
                    scale = 100 if re.search(r"AVG\((j\.)?state = ", sql) else 1
                    wanted = sorted(float(r[-1]) * scale for r in key)
                    said = sorted(float(r["value"]) for r in truth["rows"])
                    assert len(wanted) == len(said) and all(abs(a - b) < 1e-6 for a, b in zip(wanted, said)), \
                        (ident, ranged, wanted[:5], said[:5])
                    got, why = app.answer(choice)
                    if got is None:
                        refused.append(f"{ident}: {why}")
                    elif difference := _differs(got, truth["rows"], choice["split"]):
                        wrong.append(f"{ident}: {difference}")
                    else:
                        right += 1
        finally:
            app.close()
    _report("repairs", refused, wrong, right)
    assert not wrong


if __name__ == "__main__":
    unittest.main()
