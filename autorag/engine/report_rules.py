"""The rules of the administrator's reports, connected: files are read, never run; the admin says Yes; Publish carries
them into the layer's generation; the chat calculates an approved rule by its name in the report.

Glue only: rule_contract reads, rule_bind binds, rule_chain calculates and compares, the chat's own notation and guarded
calculation make every figure. Nothing enters the layer without a Yes."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, Callable, Mapping

from autorag.engine import build_run, confirm_way, rule_chain as chain
from autorag.engine import value_store as vs
from autorag.engine import generated_measures as gm
from autorag.engine.rule_bind import bind_rule
from autorag.engine.rule_contract import rules_payload
from autorag.engine.rule_redact import redact_text

FILE = "report_rules.json"  # in the generation of a published layer: the approved rules
FOLDER = "report_rules"  # beside the app's data: the files the admin added and the answers
_SUFFIXES = {".xlsm", ".xlsb", ".xls", ".xlsx", ".sql", ".bas", ".cls", ".vba"}
_LOG = logging.getLogger(__name__)


class NotCalculated(Exception):
    """The app's own reason, a sentence a person can read; never a number."""


def words_of(name: str) -> str:
    """"AnswerShare" -> "answer share"."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", str(name))
    return " ".join(re.findall(r"[^\W_]+", spaced)).casefold()


def place_of(locator: str) -> tuple[str, str]:
    """(the report's file, the macro or script in it)."""
    head = locator.split("/")[0]
    parts = locator[len(head):].strip("/").split(":") if "/" in locator else locator.split(":")[1:]
    name = next((p for p in parts if p and not re.fullmatch(r"[\d\-]+|procedure|module|query|sql|workbook", p)), "")
    return head.split(":")[0], re.sub(r"\.(bas|cls|vba)$", "", name.split("/")[-1], flags=re.IGNORECASE)


# ----- calculating with the app's own engine ----------------------------------------------------------------------------

def part_values(engine: Any, principal: str, answers: list) -> Callable[[str], dict]:
    """What rule_chain asks for: one part's figures, through the notation and the guarded calculation of the chat."""
    def values(text: str) -> dict:
        engine._tls.catalogue = None  # noqa: SLF001
        catalogue = engine.catalogue_now()
        entries = engine._plan_way._listing(catalogue, principal)  # noqa: SLF001
        engine._tls.catalogue = catalogue  # noqa: SLF001
        try:
            layer = confirm_way.Layer(catalogue, entries, "", [], engine._ask_back._members(principal))  # noqa: SLF001
            if not layer.tables:
                raise NotCalculated(gm.get_message("CONFIRM-UNSURE"))
            translated = engine._confirm_way._translate(layer, re.sub(r"(\[dbo\]|\bdbo)\.", "", text))  # noqa: SLF001
            if not translated.accepted:
                raise NotCalculated(translated.refusal.sentence)
            form = confirm_way._form(translated.plan)  # noqa: SLF001
        finally:
            engine._tls.catalogue = None  # noqa: SLF001
        calculation = engine.calculate(form, principal, translated.joins)
        out = calculation.answer
        if out.message_id:
            raise NotCalculated(out.message)
        if any(note.kind == "group_rows_limited" for note in out.answer_notes):
            raise NotCalculated(gm.get_message("CAT-REFUSE-TOO-MANY"))
        answers.append(out)
        return {tuple(str(v).strip().casefold() for v in labels): value for labels, value in calculation.rows}

    return values


def _form_of(data: Mapping[str, Any]) -> Any:
    return SimpleNamespace(groups=data["groups"], combine=SimpleNamespace(**data["combine"]),
                           parts=[SimpleNamespace(**part) for part in data["parts"]])


def _stored(form: Any) -> dict[str, Any]:
    keys = ("text", "operation", "when_none", "null_to_zero", "whole", "times")
    return {"groups": list(range(len(form.groups))), "combine": asdict(form.combine),
            "parts": [{key: getattr(part, key) for key in keys} for part in form.parts]}


# ----- the chat ---------------------------------------------------------------------------------------------------------

def asked_rule(question: str, rules: list, filler: str) -> list:
    """The approved rules the question names and asks nothing more than: every other word is a filler word. A period, a
    name or a condition in the question is never silently dropped: then no rule is used."""
    said = set(re.findall(r"[^\W_]+", question.casefold()))
    found = []
    for rule in rules:
        name = words_of(rule["name"]).split()
        joined = "".join(name)
        report = set(words_of(PurePosixPath(rule["report"]).stem).split())
        if set(name) <= said:
            rest = said - set(name)
        elif joined in said:
            rest = said - {joined}
        else:
            continue
        if not rest - set(filler.split()) - report:
            found.append((rule, bool(rest & report)))
    named = [rule for rule, by_report in found if by_report]
    return named or [rule for rule, _ in found]


# ----- an approved rule with a period, a group and a value of the person's own ------------------------------------------

def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", str(text).casefold())


def _take(said: list[str], phrase: list[str]) -> int:
    """Where `phrase` stands in `said` (taken out of it), or -1."""
    for at in range(len(said) - len(phrase) + 1):
        if phrase and said[at:at + len(phrase)] == phrase:
            del said[at:at + len(phrase)]
            return at
    return -1


def narrowing(question: str, rules: list, filler: str, columns_of: Callable[[dict], list]) -> tuple | None:
    """(rule, {group, year, month, filter}) when the question names ONE approved rule and besides it says only a year (with
    a month or not), "by <column>" and stored values of columns of the rule's one table. None: any other word, or two ways
    to read one: then no rule is used. `columns_of(rule)`: [(column, names, stored values, is a date)]."""
    from autorag.engine import language

    lang = language.load()
    found = []
    for rule in rules:
        said = _words(question)
        name = words_of(rule["name"]).split()
        if _take(said, name) < 0 and _take(said, ["".join(name)]) < 0:
            continue
        columns = columns_of(rule)
        wanted: dict[str, Any] = {"group": "", "year": 0, "month": 0, "filter": ()}
        for word in [w for w in said if re.fullmatch(r"(19|20)\d\d", w)]:
            if wanted["year"]:
                return None
            at = _take(said, [word])
            wanted["year"] = int(word)
            if at > 0 and said[at - 1] in lang.months:
                wanted["month"] = lang.months.index(said[at - 1]) + 1
                del said[at - 1]
        for keyword in ("by", "per"):
            if keyword not in said:
                continue
            at = said.index(keyword)
            hits = [(len(words), column) for column, names, _values, _date in columns for words in names
                    if said[at + 1:at + 1 + len(words)] == words]
            best = {column for length, column in hits if length == max(n for n, _ in hits)} if hits else set()
            if len(best) != 1 or wanted["group"]:
                return None
            wanted["group"] = best.pop()
            del said[at:at + 1 + max(n for n, _ in hits)]
        values = sorted(((len(_words(v)), column, v) for column, _names, stored, _date in columns for v in stored
                         if _words(v)), reverse=True)
        for _length, column, value in values:
            if _take(said, _words(value)) >= 0:
                if any(c == column for c, _ in wanted["filter"]) or any(
                        c != column and _words(v) == _words(value) for _n, c, v in values):
                    return None
                wanted["filter"] += ((column, value),)
                for names in next(names for c, names, _v, _d in columns if c == column):
                    _take(said, names)
        report = set(words_of(PurePosixPath(rule["report"]).stem).split())
        if set(said) - set(filler.split()) - report - {"in", "per", "only", "the", "year", "month"}:
            continue
        if wanted["group"] or wanted["year"] or wanted["filter"]:
            found.append((rule, wanted))
    return found[0] if len(found) == 1 else None


def _one_table(text: str) -> tuple[Any, str]:
    """(the parsed part, its table) of a part that reads one table in one SELECT; (None, "") otherwise."""
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(chain.part_text(text), read="tsql")
    except Exception:  # noqa: BLE001 - a part that cannot be read is not narrowed
        return None, ""
    tables = list(tree.find_all(exp.Table))
    if not isinstance(tree, exp.Select) or len(list(tree.find_all(exp.Select))) != 1 or len(tables) != 1:
        return None, ""
    return tree, tables[0].name


def narrowed_text(text: str, wanted: Mapping[str, Any], date: str) -> str:
    """The text of one part with the person's period, values and group added to it."""
    from sqlglot import exp

    tree, _table = _one_table(text)

    def column(name: str) -> exp.Column:
        return exp.column(exp.to_identifier(name, quoted=True))

    conditions = [exp.EQ(this=column(name), expression=exp.Literal.string(value)) for name, value in wanted["filter"]]
    if wanted["year"]:
        conditions.append(exp.EQ(this=exp.Year(this=column(date)), expression=exp.Literal.number(wanted["year"])))
    if wanted["month"]:
        conditions.append(exp.EQ(this=exp.Month(this=column(date)), expression=exp.Literal.number(wanted["month"])))
    if conditions:  # one flat chain of AND; only the report's own OR keeps its brackets
        if (where := tree.args.get("where")) is not None:
            own = where.this
            conditions.insert(0, exp.Paren(this=own.copy()) if isinstance(own, exp.Or) else own.copy())
        joined = conditions[0]
        for one in conditions[1:]:
            joined = exp.And(this=joined, expression=one)
        tree.set("where", exp.Where(this=joined))
    if wanted["group"]:
        tree.set("expressions", [column(wanted["group"]), *tree.expressions])
        tree = tree.group_by(column(wanted["group"]))
    return tree.sql(dialect="tsql")


def _columns_for(engine: Any, principal: str, question: str) -> Callable[[dict], list]:
    """[(column, its names, the stored values the person may see, is a date)] of the one table every part of a rule reads."""
    def columns_of(rule: dict) -> list:
        tables = {_one_table(part["text"])[1].casefold() for part in rule["form"]["parts"]}
        if len(tables) != 1 or "" in tables or rule["form"]["groups"]:
            return []
        table = tables.pop()
        engine._tls.catalogue = None  # noqa: SLF001
        catalogue = engine.catalogue_now()
        entries = engine._plan_way._listing(catalogue, principal)  # noqa: SLF001
        engine._tls.catalogue = catalogue  # noqa: SLF001
        engine._tls.ask_members = None  # noqa: SLF001 - the values the question names are searched
        values = engine._plan_way._values(catalogue, entries, question, principal)  # noqa: SLF001
        marker = vs.QUESTION.set(question)
        try:
            members = engine._ask_back._members(principal)  # noqa: SLF001
        finally:
            vs.QUESTION.reset(marker)
            engine._tls.ask_members = None  # noqa: SLF001
            engine._tls.catalogue = None  # noqa: SLF001
        layer = confirm_way.Layer(catalogue, entries, question, list(values), members)
        shown = {e["id"] for e in entries}
        found = []
        for entry in catalogue.entries:
            if entry.kind != gm.COLUMN or entry.id not in shown or entry.table.split(".")[-1].casefold() != table:
                continue
            names = [words_of(entry.column).split(), words_of(entry.name).split()]
            names += [n[:-1] for n in names if len(n) > 1 and n[-1] == "name"]
            found.append((entry.column, [n for n in names if n], layer.stored(entry.id), entry.role == gm.R_DATE))
        return found

    return columns_of


def _whole(value: Any) -> Any:
    """A count is written as a count: 457, not 457.00."""
    return int(value) if value is not None and value == int(value) else value


def _lines(evidence: str, closed: Any) -> str:
    """The lines of a calculation as a person may see them: secrets and private addresses removed, and no written value on
    a line that names a column the app keeps closed."""
    lines = redact_text(evidence).text.splitlines()
    for at, line in enumerate(lines):
        if any(re.search(rf"\b{re.escape(column)}\b", line, re.IGNORECASE) for column in closed):
            lines[at] = re.sub(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"", "'…'", line)
    return "\n".join(lines).strip()


def answer(question: str, principal: str, engine: Any, store: Any, say: Callable[..., str]) -> Any:
    """None: no approved rule is asked; the chat goes its usual way."""
    generation = store.active_generation() if store is not None else None
    if generation is None or not (store.gen_dir(generation) / FILE).is_file():
        return None
    with store.reader_for(generation) as reader:
        rules = json.loads(reader.read_file(FILE).decode("utf-8"))
    found = asked_rule(question, rules, say("filler"))
    wanted: dict[str, Any] = {}
    date = ""
    if not found:
        columns_of = _columns_for(engine, principal, question)
        one = narrowing(question, rules, say("filler"), columns_of)
        if one is None:
            return None
        rule, wanted = one
        dates = [column for column, _names, _values, is_date in columns_of(rule) if is_date]
        if wanted["year"] and (len(dates) != 1 or rule["period"] != "all"):
            return None  # which date, or a period beside the report's own: not guessed
        date = dates[0] if wanted["year"] else ""
        found = [rule]
    from autorag.engine import answer_engine as ae

    if len(found) > 1:
        return ae.Answer(ae.ar.TEXT, text=say("which", names=", ".join(f"{r['name']} {PurePosixPath(r['report']).stem}"
                                                                      for r in found)))
    rule, answers = found[0], []
    form, values = _form_of(rule["form"]), part_values(engine, principal, answers)
    if wanted:
        plain, values = values, (lambda text: plain(narrowed_text(text, wanted, date)))
        if wanted["group"]:
            form.groups = [wanted["group"]]
    try:
        figures = chain.calculate(form, values)
    except NotCalculated as refusal:
        return ae.Answer(ae.ar.REFUSAL, message_id="CONFIRM-UNSUPPORTED", message=str(refusal))
    rows = [(labels, value * 100 if rule["percent"] else _whole(value)) for labels, value in sorted(figures.items())
            if value is not None]
    if not rows:
        return ae.Answer(ae.ar.REFUSAL, message_id="CONFIRM-UNSURE", message=gm.get_message("CONFIRM-UNSURE"))
    shown = engine._combined(answers[-1], rows, percent=rule["percent"])  # noqa: SLF001
    note = say("source", name=rule["name"], report=rule["report"])
    if rule["period"] != "all":
        note += " " + say("period", period=rule["period"].replace("..", " – "))
    if wanted:
        said = [say("by", column=wanted["group"])] if wanted["group"] else []
        if wanted["year"]:
            said.append(f"{wanted['year']}-{wanted['month']:02d}" if wanted["month"] else str(wanted["year"]))
        said += [f"{column} = {value}" for column, value in wanted["filter"]]
        note += " " + say("narrowed", what=", ".join(said))
    return replace(shown, read_note=note,
                   resources=tuple(dict.fromkeys(path for one in answers for path in one.resources)))


# ----- the admin's pages ------------------------------------------------------------------------------------------------

class ReportRules:
    def __init__(self, svc: Any, data_root: Path, *, engine: Callable[[], Any], say: Callable[..., str],
                 publisher: Callable[[str], None] | None = None, private: Any = None,
                 knowledge: Callable[[], Any] = lambda: None) -> None:
        """`engine`: the chat's engine now (None: nothing is published). `private`: the Build's review service, which
        opens closed columns."""
        self.svc, self.root, self.engine, self.say = svc, Path(data_root), engine, say
        self.publisher, self.private, self.knowledge = publisher, private, knowledge
        self.folder = self.root / FOLDER
        self._lock = threading.RLock()
        self._seen: tuple[Any, Any] = (None, None)
        self._differing: dict[tuple, bool] = {}

    # ---- files and answers -------------------------------------------------------------------------------------------

    def add(self, files: Mapping[str, bytes]) -> int:
        """Keeps the files (read later, never run). Returns how many the app can read at all."""
        kept = 0
        with self._lock:
            target = self.folder / "files"
            target.mkdir(parents=True, exist_ok=True)
            for name, content in files.items():
                base = PurePosixPath(str(name).replace("\\", "/")).name
                if PurePosixPath(base).suffix.casefold() not in _SUFFIXES or not content:
                    continue
                (target / base).write_bytes(content)
                kept += 1
        return kept

    def files(self) -> dict[str, bytes]:
        target = self.folder / "files"
        return {p.name: p.read_bytes() for p in sorted(target.iterdir())} if target.is_dir() else {}

    def answers(self) -> dict[str, str]:
        path = self.folder / "answers.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def _keep(self, answers: Mapping[str, str]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / "answers.part"
        part.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
        part.replace(self.folder / "answers.json")

    # ---- reading ------------------------------------------------------------------------------------------------------

    def _closed(self, principal: str, packages: Any) -> dict[str, tuple[str, str]]:
        """{column name: (table.column as said, what opens it)}: every column the app keeps closed now."""
        closed = {c.resource.name.casefold(): (f"{p.payload.table.name}.{c.resource.name}",
                                               "build:" + column_key(c.resource.name))
                  for p in packages for c in p.payload.columns if c.privacy != "public"}
        knowledge = self.knowledge()
        if knowledge is not None and principal:  # a column that looks like people waits on the published layer
            for table, entries in knowledge.columns(principal).get("tables", ()):
                for entry in entries:
                    found = entry["proposal"]
                    if found.kind in (gm.P_PERSONAL, gm.P_NAMES) and entry.get("choice") != gm.USE:
                        closed.setdefault(found.column.casefold(), (f"{str(table).split('.')[-1]}.{found.column}",
                                                                    found.subject))
        return closed

    def _read(self, principal: str = "") -> dict[str, Any] | None:
        """None: there is no finished Build yet. Else every rule with its state, saved places and question id."""
        try:
            if hasattr(build_run, "approve_all"):  # one map for each group of like lists
                _outcome, packages, maps = build_run.approve_all(self.root, self.svc)
            else:
                _outcome, packages, approved = build_run.approve(self.root, self.svc)
                maps = (approved,)
        except Exception as error:  # noqa: BLE001 - no Build or one that changed: said on the page
            _LOG.info("report_rules_no_build reason=%s", type(error).__name__)
            return None
        files = self.files()
        shut = self._closed(principal, packages)
        mark = (tuple(m.map.hash for m in maps), tuple((n, hashlib.sha256(c).hexdigest()) for n, c in files.items()),
                tuple(sorted(shut)))
        if self._seen[0] == mark:
            return self._seen[1]
        bundle = rules_payload(files)
        catalog = chain.catalog_of(packages)
        best: dict[tuple[str, str], Any] = {}
        others: list = []
        for one in maps:  # a rule belongs to the group that holds its table
            binding = bind_rule(bundle, one.map.group, packages)
            questions = chain.hole_questions(binding)
            cells = {(q["source"], q["name"]): q["value"] for q in questions if q["value"] is not None}
            measures, others = chain.measures(bundle, binding, cells, catalog)
            for measure in measures:
                key = (measure.unit_id, measure.name)
                if key not in best or _rank(measure) > _rank(best[key]):
                    best[key] = measure
        found = list(best.values())
        units = {unit.id: unit for unit in bundle.units}
        rules = []
        for measure in found:
            unit = units[measure.unit_id]
            report, macro = place_of(measure.place)
            mark_id = hashlib.sha256(f"{report}|{unit.evidence_hash}|{measure.name}".encode()).hexdigest()[:16]
            needs = tuple(said for column, said in shut.items()
                          if re.search(rf"\b{re.escape(column)}\b", unit.evidence, re.IGNORECASE))
            rules.append({"id": mark_id, "measure": measure, "report": report, "macro": macro, "needs": needs,
                          "saved": None, "lines": _lines(unit.evidence, shut)})
        for report, content in files.items():
            if PurePosixPath(report).suffix.casefold() not in {".xlsm", ".xlsx"}:
                continue
            here = [r for r in rules if r["report"] == report and r["measure"].form is not None
                    and r["measure"].state in (chain.UNDERSTOOD, "contradiction")]
            try:
                places = chain.saved_places(content, [r["measure"] for r in here])
            except Exception as error:  # noqa: BLE001 - a workbook without readable figures: nothing to compare with
                _LOG.info("report_rules_no_figures reason=%s", type(error).__name__)
                continue
            for number, rule in enumerate(here):
                rule["saved"] = None if isinstance(places[number], str) else (content, places[number])
        read = {"rules": rules, "others": [(p.locator, _lines(units[p.unit_id].evidence, shut)) for p in others
                                           if p.reason == "part_of_the_report_unreadable"],
                "files": tuple(files)}
        self._seen = (mark, read)
        return read

    def _compare(self, rule: Mapping[str, Any], principal: str) -> dict[str, Any]:
        """{status: same | differs | not_compared | not_calculated, figures, saved, calculated, place, why, percent}."""
        engine, measure = self.engine(), rule["measure"]
        if engine is None:
            return {"status": "not_calculated", "why": self.say("publish_first"), "percent": False}
        try:
            calculated = chain.calculate(measure.form, part_values(engine, principal, []))
        except NotCalculated as refusal:
            return {"status": "not_calculated", "why": str(refusal), "percent": False}
        except Exception as error:  # noqa: BLE001 - named, never a number
            _LOG.warning("report_rules_calculation_failed reason=%s", type(error).__name__)
            return {"status": "not_calculated", "why": self.say("error"), "percent": False}
        first = next((v for _k, v in sorted(calculated.items()) if v is not None), None)
        if rule["saved"] is None:
            return {"status": "not_compared", "calculated": _shown(first, False), "percent": False}
        content, place = rule["saved"]
        result, count = chain.compare(content, measure, place, calculated)
        from openpyxl import load_workbook
        from io import BytesIO

        book = load_workbook(BytesIO(content), data_only=True, keep_links=False)
        cells = {cell: (book[sheet][cell].value, "%" in book[sheet][cell].number_format, binding.group)
                 for (sheet, cell), binding in place.bindings.items()}
        book.close()
        percent = any(is_percent for _v, is_percent, _g in cells.values())
        by_label = {chain.group_label(key): value for key, value in calculated.items()}
        different = {d.place.rsplit("!", 1)[-1] for d in result.differences}
        cell = next((c for c in cells if c in different), next(iter(cells), ""))
        saved, _p, label = cells.get(cell, (None, False, ""))
        got = by_label.get(label if label in by_label else "", first)
        status = {"same_in_all": "same", "differs": "differs"}.get(result.status, "not_compared")
        return {"status": status, "figures": count, "percent": percent, "place": f"{place.sheet} {cell}",
                "saved": _shown(saved, percent), "calculated": _shown(got, percent), "label": label,
                "count_different": len(different)}

    def _differs(self, rule: Mapping[str, Any], principal: str) -> bool:
        """The app's number is not the one saved in the report. Calculated once for each published data."""
        if rule["saved"] is None:
            return False
        store = getattr(self, "store", None)
        key = (self._seen[0], rule["id"], principal, id(self.engine()),
               store.active_generation() if store is not None else None)
        if key not in self._differing:
            self._differing[key] = self._compare(rule, principal)["status"] == "differs"
        return self._differing[key]

    def _describe(self, form: Any) -> str:
        def one(part: Any) -> str:
            columns = " × ".join(words_of(getattr(ref, "column", ref)) for ref in part.columns)
            text = self.say("op_" + part.operation, column=columns)
            conditions = [self.say("cond", column=words_of(f["ref"].column), op=self.say("cmp_" + _CMP.get(f["op"], "eq")),
                                   value=self.say("or").join(str(v) for v in f.get("values", ()))) for f in part.filters]
            return text + (" " + self.say("where") + " " + self.say("and").join(conditions) if conditions else "")

        said = one(form.parts[0])
        if form.combine.divide == "part":
            said = self.say("divided", part=said, whole=one(form.parts[1]))
        if form.groups:
            said += " " + self.say("per_group")
        return said

    # ---- the pages ----------------------------------------------------------------------------------------------------

    def _state(self, rule: Mapping[str, Any], answers: Mapping[str, str]) -> str:
        """approved | declined | later | question | contradiction | closed | unread."""
        measure = rule["measure"]
        chosen = answers.get(rule["id"], "")
        if rule["needs"]:
            return "closed"
        if measure.state == chain.UNDERSTOOD:
            return {"yes": "approved", "no": "declined"}.get(chosen, "question")
        if measure.state == "contradiction" and measure.form is not None:
            return {"yes": "approved", "no": "declined"}.get(chosen, "contradiction")
        return "unread"

    def overview(self, principal: str = "") -> dict[str, Any]:
        with self._lock:
            if not self.files():
                return {"screen": "empty"}
            read = self._read(principal)
            if read is None:
                return {"screen": "no_build"}
            answers = self.answers()
            published = self._published()
            reports: dict[str, dict[str, Any]] = {name: {"name": name, "items": []} for name in read["files"]}
            asked: set[str] = set()
            waiting = 0
            for rule in read["rules"]:
                measure, state = rule["measure"], self._state(rule, answers)
                item = {"name": words_of(measure.name) if measure.name else self.say("a_figure"), "macro": rule["macro"],
                        "state": state, "why": "", "link": "", "warn": "", "lines": ""}
                if state == "unread":
                    item["why"], item["lines"] = self._why(measure), rule["lines"]
                # said until the admin has published; which of two ways is meant is asked on its own page
                if state in ("question", "approved") and rule["id"] not in published and self._differs(rule, principal):
                    item["warn"] = self.say("differs_from")
                if state == "closed":
                    if rule["needs"] in asked:
                        continue
                    asked.add(rule["needs"])
                if state == "contradiction":
                    if measure.name in asked:
                        continue
                    asked.add(measure.name)
                if state in ("question", "contradiction", "closed"):
                    item["link"] = rule["id"]
                    waiting += 1
                if state == "declined" and measure.state == "contradiction":
                    item["state"] = "other_way"
                if state == "approved":
                    item["state"] = "in_chat" if rule["id"] in published else "approved"
                reports.setdefault(rule["report"], {"name": rule["report"], "items": []})["items"].append(item)
            for locator, lines in read["others"]:
                report, macro = place_of(locator)
                reports.setdefault(report, {"name": report, "items": []})["items"].append(
                    {"name": self.say("a_part"), "macro": macro, "state": "unread", "why": self.say("unreadable_why"),
                     "link": "", "warn": "", "lines": lines})
            changed = {r["id"] for r in read["rules"] if self._state(r, answers) == "approved"} != published
            return {"screen": "overview", "reports": list(reports.values()), "waiting": waiting, "changed": changed}

    def _why(self, measure: Any) -> str:
        names = ", ".join(n.split(".")[-1] for n in measure.names)
        for key in (measure.reason if "_" in measure.reason and not measure.state == "not_understood"
                    else "RULE-QUERY-" + measure.reason,):
            text = self.say.text(key) if hasattr(self.say, "text") else ""
            if text:
                return f"{text} ({names})" if names else text
        return self.say("unknown_why")

    def question(self, ident: str, principal: str) -> dict[str, Any]:
        with self._lock:
            read = self._read(principal)
            rule = next((r for r in (read or {}).get("rules", ()) if r["id"] == ident), None)
            if rule is None:
                return self.overview(principal)
            measure = rule["measure"]
            data: dict[str, Any] = {"screen": "question", "id": ident, "sides": []}
            if rule["needs"]:
                names = ", ".join(label for label, _subject in rule["needs"])
                return {**data, "title": self.say("closed_title", column=names),
                        "text": self.say("closed_text", column=names, report=rule["report"]),
                        "choices": [("open", self.say("open")), ("later", self.say("later"))]}
            title = words_of(measure.name)
            if measure.state == "contradiction":
                others = [r for r in read["rules"] if r["measure"].name == measure.name
                          and r["measure"].state == "contradiction" and r["measure"].form is not None]
                for other in others:
                    result = self._compare(other, principal)
                    data["sides"].append({"head": self.say("way_of", macro=other["macro"], report=other["report"]),
                                          "number": result.get("calculated") or result.get("why", ""),
                                          "label": self.say("app_number"), "text": self._describe(other["measure"].form),
                                          "choice": other["id"] if result.get("calculated") else "", "macro": other["macro"]})
                return {**data, "no_default": True, "title": self.say("which_title", name=title), "text": self.say("which_text", name=title),
                        "choices": [(s["choice"], self.say("use", macro=s["macro"])) for s in data["sides"] if s["choice"]]
                        + [("later", self.say("later"))]}
            result = self._compare(rule, principal)
            data["text"] = self.say("rule_is", text=self._describe(measure.form))
            if result["status"] == "not_calculated":
                return {**data, "title": title, "sides": [{"head": self.say("not_calculated"), "number": "",
                                                           "label": "", "text": result["why"], "choice": ""}],
                        "choices": [("later", self.say("later"))]}
            group = self.say("for_group", group=result["label"].replace("|", ", ").title()) if result.get("label") else ""
            if result.get("saved") is not None:
                data["sides"] = [
                    {"head": self.say("saved"), "number": result["saved"], "label": group,
                     "text": self.say("at_place", place=result["place"]), "choice": ""},
                    {"head": self.say("calculated"), "number": result["calculated"], "label": group,
                     "text": self.say("same_all", count=result["figures"]) if result["status"] == "same"
                     else self.say("different", count=result["count_different"], all=result["figures"]), "choice": ""}]
            else:
                data["sides"] = [{"head": self.say("calculated"), "number": result["calculated"], "label": "",
                                  "text": self.say("no_saved"), "choice": ""}]
            if result["status"] == "differs":  # may be our own misunderstanding: nothing is urged, "Later" is the red one
                data["warn"], data["no_default"] = self.say("differs_from"), True
            data["title"] = self.say("same_title" if result["status"] == "same" else "differs_title"
                                     if result["status"] == "differs" else "new_title", name=title)
            return {**data, "choices": [("yes", self.say("yes")), ("no", self.say("no")), ("later", self.say("later"))]}

    def decide(self, principal: str, ident: str, choice: str) -> str:
        """"saved" | "stale" | "invalid". A Yes is taken only for a figure the app has calculated just now."""
        with self._lock:
            read = self._read(principal)
            rule = next((r for r in (read or {}).get("rules", ()) if r["id"] == ident), None)
            if rule is None:
                return "stale"
            answers = self.answers()
            measure = rule["measure"]
            if measure.state == "contradiction" and choice not in ("yes", "no", "later", "open"):  # one of the two ways
                picked = next((r for r in read["rules"] if r["id"] == choice and r["measure"].name == measure.name
                               and r["measure"].state == "contradiction"), None)
                if picked is None:
                    return "invalid"
                rule, measure, ident = picked, picked["measure"], picked["id"]
                choice = "picked"
            if choice == "later":
                return "saved"
            if choice == "open":
                if not rule["needs"]:
                    return "invalid"
                for _label, subject in rule["needs"]:
                    if subject.startswith("build:"):  # takes effect at the next copy
                        result = self.private.set_private_open(principal, subject, True) if self.private else "invalid"
                    else:
                        knowledge = self.knowledge()
                        result = knowledge.choose(subject, gm.USE, by=principal, name="", words=(), time_column="") \
                            if knowledge is not None else "invalid"
                    if result != "saved":
                        return "failed"
                self._seen = (None, None)
                return "saved"
            if choice == "no" and measure.form is not None:
                answers[ident] = "no"
            elif measure.form is not None and (choice == "yes" and measure.state == chain.UNDERSTOOD
                                               or choice == "picked"):
                if self._compare(rule, principal)["status"] == "not_calculated":
                    return "stale"
                for other in read["rules"]:  # one name, one meaning: the other way of a contradiction is not used
                    if other["measure"].name == measure.name and other["measure"].state == "contradiction":
                        answers[other["id"]] = "no"
                answers[ident] = "yes"
            else:
                return "invalid"
            self._keep(answers)
            return "saved"

    # ---- publishing ---------------------------------------------------------------------------------------------------

    def payload(self, principal: str) -> bytes:
        """What Publish puts into the generation: the approved rules that are still read the same way."""
        with self._lock:
            if not self.files():
                return b"[]"
            read = self._read(principal)
            answers = self.answers()
            approved = []
            for rule in (read or {}).get("rules", ()):
                measure = rule["measure"]
                if self._state(rule, answers) != "approved":
                    continue
                percent = False
                if rule["saved"] is not None:
                    from openpyxl import load_workbook
                    from io import BytesIO

                    content, place = rule["saved"]
                    book = load_workbook(BytesIO(content), data_only=True, keep_links=False)
                    percent = any("%" in book[s][c].number_format for s, c in place.bindings)
                    book.close()
                approved.append({"id": rule["id"], "name": measure.name, "report": rule["report"],
                                 "percent": percent, "period": measure.period, "form": _stored(measure.form)})
            return json.dumps(approved, ensure_ascii=False).encode("utf-8")

    def _published(self) -> set[str]:
        store = getattr(self, "store", None)
        generation = store.active_generation() if store is not None else None
        if generation is None or not (store.gen_dir(generation) / FILE).is_file():
            return set()
        with store.reader_for(generation) as reader:
            return {rule["id"] for rule in json.loads(reader.read_file(FILE).decode("utf-8"))}

    def publish(self, principal: str) -> str:
        if self.publisher is None:
            return "stale"
        try:
            self.publisher(principal)
        except Exception as error:  # noqa: BLE001 - the layer in use stays
            _LOG.error("report_rules_publish_failed err=%s", type(error).__name__)
            return "failed"
        return "saved"


def _rank(measure: Any) -> int:
    return {chain.UNDERSTOOD: 4, "contradiction": 4, "closed": 3, "needs_answer": 2, "not_in_your_data": 0}.get(measure.state, 1)


_CMP = {"=": "eq", "<>": "ne", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}


def _shown(value: Any, percent: bool) -> str | None:
    if value is None:
        return None
    if not isinstance(value, (int, float, Decimal)):
        return str(value)
    number = Decimal(str(value)) * (100 if percent else 1)
    if number == number.to_integral_value():
        return f"{int(number):,}" + (" %" if percent else "")
    return f"{number:,.2f}" + (" %" if percent else "")
