"""run-ask-plan: a calculation question the word reader does not answer exactly is READ as a plan of the catalogue and shown
for a click. Never a number before the click; after it the core calculates (`AnswerEngine.calculate`, the guarded path).

This module decides what is shown and keeps the shown readings of a conversation; it reads no data itself.
Hooks for later: `candidates` is the one place where plans are made (a model's plan goes first there, V2); `clicked` is the
one place where the answer of a confirmed reading leaves (wording of the result, follow-up questions)."""
from __future__ import annotations

import collections
import datetime as _dt
import hashlib
import itertools
import logging
import re
import time
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import ask_back
from autorag.engine import loose_values
from autorag.engine import catalogue as cg
from autorag.engine import followup
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import meanings
from autorag.engine import metric_builder as mb
from autorag.engine import plan_list
from autorag.engine import open_filter
from autorag.engine import plan_rules
from autorag.engine import policy_gate as pg
from autorag.engine import question_plan as qp
from autorag.engine import ranking_bindings as rb
from autorag.engine import read_words
from autorag.engine import value_store as vs
from autorag.engine import wording
from autorag.engine.config import ConfigService, get_engine_setting, get_message

_LOG = logging.getLogger(__name__)
_OWN_MODE = {"fast": "off", "automatic": "automatic", "deep": "always"}  # a user's level on this path
NOTHING_CALLED = "PLAN-SAY-NOT-FOUND"
ASK = "PLAN-SAY-WHICH"  # the message id of a reply that only offers readings
_SECOND = (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX)  # what is taken over the totals of a parent thing
_ADDED = ("amount", "quantity")  # roles that are added up line by line


@dataclass(frozen=True)
class ModelRead:
    """What the model's reading gave: a checked plan with the words it accounts for, or the words no plan covers, or a list
    that did not fit."""

    form: dict[str, Any] | None = None
    explained: tuple[str, ...] = ()
    ask: tuple[tuple[str, str], ...] = ()  # (words, entry) only the model ties together
    also: tuple[tuple[str, str], ...] = ()  # (words, another entry) those words name as well
    left: tuple[str, ...] = ()
    too_big: bool = False
    listing: str = ""
    shown: tuple[Mapping[str, Any], ...] = ()


def _as_well(form: Mapping[str, Any], also: Sequence[tuple[str, str]], entries: Sequence[Mapping[str, Any]]
             ) -> list[tuple[dict[str, Any], tuple[str, ...]]]:
    """Two figures fit the words: the same plan for the other one, so both are choices and neither is taken alone."""
    known = {x["id"]: x for x in entries}
    out = []
    for said, identifier in also:
        ready, click, needs = plan_list.operations_of(known[identifier])
        if form["operation"] in (*ready, *click, *needs):
            out.append(({**form, "column": identifier}, (said,)))
    return out


@dataclass
class _Pending:
    shown: dict[str, tuple[dict[str, Any], str]]  # button value -> (plan, sentence)
    question: str
    access: object
    mark: str  # the catalogue the readings were made from
    thought: bool = False  # the model has already thought about this question
    follow: bool = False  # the reading continues the last confirmed one: its sentence stands above the number
    learnt: Mapping[str, Mapping[str, str]] = field(default_factory=dict)  # button value -> word -> entry
    notes: Mapping[str, str] = field(default_factory=dict)  # text attached to a button, such as a dropped word


@dataclass(frozen=True)
class _Direct:
    """A question answered at once, without a card: read into a plan only if the next sentence continues it."""

    question: str
    numbers: tuple[Any, ...]
    access: object
    mark: str
    at: _dt.datetime


def _as_numbers(found: Sequence[Any]) -> list[str]:
    return sorted("" if v is None else format(Decimal(str(v)).normalize(), "f") for v in found)


def _mark(catalogue: Any) -> str:
    """Changes when a name, a formula, a date column or a permission to calculate changes."""
    model = catalogue.model
    seen = repr((catalogue.entries, catalogue.model_fingerprint, model.tables, model.measures, model.dimensions))
    return hashlib.sha256(seen.encode("utf-8")).hexdigest()


def _event_keys(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """Foreign-key columns that count distinct named parent things with a stated event ("members who borrowed")."""
    if {op for op, group in words["operations"].items() if _said(question, group)} - {gm.ROWS, gm.DIFFERENT}:
        return {}  # "how much did members pay" is a sum, never a count of members
    tables = [entry for entry in entries if entry["kind"] == gm.TABLE]
    out: dict[str, tuple[str, ...]] = {}
    for family in plan_rules.verb_families().values():
        said = tuple(_said(question, family["verbs"]))
        if not said:
            continue
        for event in tables:
            if not plan_rules._table_of(event, family) or plan_list.found(question, event["name"]):  # noqa: SLF001
                continue
            for parent, identifier in event.get("many", {}).items():
                target = next((e for e in tables if e["id"] == parent and plan_list.found(question, e["name"])), None)
                key = next((e for e in entries if e["id"] == identifier and e["role"] == gm.R_ID
                            and gm.DIFFERENT in (*e["operations"], *e["waiting"])), None)
                if target is not None and key is not None:
                    out[identifier] = tuple(dict.fromkeys((*out.get(identifier, ()), *said)))
    return out


def _per(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> str:
    """The id of the parent table whose totals are meant ("average order value", "the average value of an order", "amount
    per order"): the average, largest or smallest of a PARENT thing is taken over its totals, never over its lines. Else ""."""
    text = question.casefold()
    if not any(_said(text, words["operations"][op]) for op in _SECOND):
        return ""
    by_id = {e["id"]: e for e in entries}
    for parent in dict.fromkeys(p for e in entries for p in e.get("parents", ())):
        table = by_id.get(parent)
        if table is None:
            continue
        noun = " ".join(_tokens(" ".join(gm.words_of(table["name"]))))
        said = " ".join(_tokens(question))
        if not noun or not re.search(rf"(?<![\w-]){re.escape(noun)}(?![\w-])", said):
            continue
        if re.search(rf"\b(?:each|every|by) (?:[^\W_]+ )?{re.escape(noun)}\b", said) or re.search(rf"\b{re.escape(noun)} (?:date|detail|line|item)\b", said):
            continue
        own = {t for e in entries if e["table"] == table["table"] and e["kind"] != gm.TABLE and e["role"] != gm.R_DATE
               for t in _tokens(" ".join(gm.words_of(e["id"].split(".")[-1])))}
        figure = bool(_said(text, words["figure_words"]))
        if own & (set(_tokens(question)) - set(noun.split())):
            continue  # the table holds that figure itself (an invoice's Total, a track's price)
        lines = {" ".join(_tokens(" ".join(gm.words_of(e["name"])))) for e in entries
                 if e["kind"] == gm.TABLE and parent in e.get("parents", ())}
        if not figure and any(n != noun and re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", said) for n in lines):
            continue  # "payment per customer": the payments are averaged, for each customer
        return parent
    return ""


def _nothing_called(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> list[str]:
    """The words of the question that name nothing this person can see."""
    table = next((e for e in entries if e["kind"] == gm.TABLE), None)
    if table is None:
        return []
    known = [w for e in entries for text in (e["name"], e["id"], e["table"], e["meaning"], *(n[0] for n in e.get("names", ())))
             for w in (*re.findall(r"[^\W_]+", text), *gm.words_of(text))]
    known += [w for e in entries for w in e.get("verbs", ())]
    known += [w for part in ("operations", "numbers") for group in words[part].values() for w in group]
    known += [*words["split"], *words["rank"], *words["time"], *language.load().months]
    known += [w + "s" for w in known] + [w.removesuffix("s") for w in known]
    form = {"operation": gm.ROWS, "column": table["id"], "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
    roots = {_stem(t) for w in known for t in _tokens(w)}
    conditions = {w.casefold() for w in get_engine_setting("answer", "condition_words")}

    def like_a_name(word: str) -> bool:  # "rented" stands near "rental": not "nothing called"
        stem = _stem((_tokens(word) or [word])[0])
        return any(stem == root or (min(len(stem), len(root)) >= 4 and (stem.startswith(root) or root.startswith(stem)))
                   for root in roots)

    return [w for w in qp.unused(question, form, entries, words, known)
            if not w.isdigit() and w != qp.TWO_QUESTIONS and w.casefold() not in conditions and not like_a_name(w)]


def _blocked(rule: "plan_rules.NoSubstitute") -> tuple[str, dict[str, str]]:
    """What is said when the figure the words mean can not be calculated: it waits, or it can not be added up; a figure
    without the right reads like a name the data does not have."""
    if rule.why == "waits":
        return "PLAN-SAY-NOT-CONFIRMED", {"word": rule.word[:1].upper() + rule.word[1:]}
    if rule.why == "not_summable":
        return "CAT-REFUSE-OPERATION", {"operation": rule.operation, "name": rule.target["name"],
                                        "reason": get_message(cg.NOT_ALLOWED)}
    return NOTHING_CALLED, {}


def word_reason(question: str, entries: Sequence[Mapping[str, Any]], everything: Sequence[Any], values: Sequence[str],
                words: Mapping[str, Any], tell_rights: bool) -> tuple[str, list[str]]:
    """Why a word of the question stopped it: ("protected", []) it names a personal column of a table this person sees (or
    anything without the right, when the admin lets that be said); ("unknown", words) nothing this person may see is called so,
    a hidden name and a table without the right like an invented word; ("", []) no word of the question is the reason.
    `everything`: the entries of the whole catalogue."""
    said = [{**e, "names": [*e.get("names", ()), *((v, "", "") for v in values)]} for e in entries]
    unknown = _nothing_called(question, said, words)
    seen = {e["id"] for e in entries}
    closed: set[str] = set()
    tables = {e["table"] for e in entries}
    for entry in everything:
        if entry.id not in seen and (tell_rights or (entry.role == gm.R_PERSONAL and (entry.id.rpartition(".")[0] or entry.id) in tables)):
            names = (entry.name, " ".join(gm.words_of(entry.id.split(".")[-1])), *(n[0] for n in entry.names))
            closed |= {s for name in names for s in plan_list.stems(name)}
    if any(set(plan_list.stems(w)) & closed for w in unknown):
        return "protected", []  # nothing of it is named: no stored name, table or value
    return ("unknown", unknown) if unknown else ("", [])


def asks_closed_names(question: str, entries: Sequence[Mapping[str, Any]], everything: Sequence[Any],
                      words: Mapping[str, Any]) -> bool:
    """"Which customer has the most ...?" while the customers' names are not opened: a ranking whose FIRST named table (the
    thing ranked: an order's "ShipName" says nothing about "which customer ... orders"; what is counted, "most ORDERS", is
    not the thing ranked) has a name column this person does not see. Only the reason of a refusal; a table without the right is never in `entries`."""
    if not _said(question.casefold(), words["rank"]):
        return False
    seen = {e["id"] for e in entries}
    closed = {e.table for e in everything if e.id not in seen and e.role == gm.R_PERSONAL and e.state != "confirmed"  # no Yes
              and "name" in {w.casefold() for w in gm.words_of(e.id.split(".")[-1])}}
    called = {e["table"]: set(plan_list.stems(gm.words_of(e["table"].split(".")[-1])[-1])) for e in entries}
    before = ""
    for word in _tokens(question):
        named = {table for table, stems in called.items() if stems & set(plan_list.stems(word))}
        counted, before = before in words["counted_after"], word.casefold()
        if named and not counted:
            return bool(named & closed)
    return False


def _last_week(today: Any) -> str:
    """The week before this one, a week beginning on the configured day (`app.week_start`, as everywhere in the app)."""
    start = language.load().weekdays.index(str(ConfigService().load().get("app.week_start")).casefold())
    first = today - _dt.timedelta(days=(today.weekday() - start) % 7 + 7)
    return f"from {first} to {first + _dt.timedelta(days=6)}"


def dated(question: str, today: Any, *, first: bool) -> str:
    """"last year", "this month": the real dates, in the words a question with a date uses. One reader for a first question
    and a follow-up; "the month before" is a first question's only (a follow-up counts it from its last reading)."""
    lang = language.load()
    before = today.replace(day=1) - _dt.timedelta(days=1)
    said = {"this_year": f"in {today.year}", "last_year": f"in {today.year - 1}",
            "this_month": f"in {lang.months[today.month - 1].capitalize()} {today.year}",
            "last_month": f"in {lang.months[before.month - 1].capitalize()} {before.year}",
            "yesterday": f"on {today - _dt.timedelta(days=1)}", "last_week": _last_week(today)}
    if first:
        said.update(previous_year=said["last_year"], previous_month=said["last_month"])
    for key, phrases in get_engine_setting("answer", "relative_periods").items():
        if key in said:
            question = re.sub(rf"(?<![\w-])(?:(?:in|for|during)\s+)?(?:{lang.alternatives(phrases)})(?![\w-])", said[key],
                              question, flags=re.IGNORECASE)
    return question


def period_without_removed_value(form: Mapping[str, Any], question: str, today: Any) -> dict[str, Any]:
    """Drop only a period introduced by a removed stored value; relative dates are expanded before comparison."""
    period = dated(question, today, first=True)
    year, month = form.get("year", 0), form.get("month", 0)
    if year and str(year) not in period:
        return {**form, "year": 0, "month": 0, "date": ""}
    if month:
        month_num = int(month) if isinstance(month, str) and month.isdigit() else (
            month if isinstance(month, int) and not isinstance(month, bool) else 0)
        if month_num and month_num not in qp._months_named(period):
            return {**form, "year": 0, "month": 0, "date": ""}
        if not month_num and str(month).casefold() not in period.casefold():
            return {**form, "year": 0, "month": 0, "date": ""}
    return dict(form)


def _cannot(question: str, words: Mapping[str, Any]) -> str:
    """What no reading can express, said as it is: leaving values out, the smallest groups."""
    if _said(question, get_engine_setting("answer", "leave_out_words")):
        return "PLAN-SAY-NO-EXCLUDE"
    lang = language.load()
    numbers = lang.alternatives([w for n, group in words["numbers"].items() for w in (n, *group)])
    bottom = lang.alternatives(get_engine_setting("answer", "followup")["bottom_words"])
    number = rf"(?:\d+|{numbers})"
    if re.search(rf"(?<![\w-])(?:(?:{bottom})\s+{number}|{number}\s+(?:{bottom}))(?![\w-])", question, re.IGNORECASE):
        return "PLAN-SAY-NO-BOTTOM"
    return ""


def _letter_for_letter(question: str, last: Mapping[str, Any], form: Mapping[str, Any],
                       entries: Sequence[Mapping[str, Any]]) -> bool:
    """One thing changed, and it stands in the sentence as it is written: a year, a month, a stored value, a column name."""
    changed = [k for k in ("operation", "column", "date", "filters", "split", "year", "month", "top")
               if last.get(k, "") != form.get(k, "")]
    if len(changed) != 1:
        return False
    names = {e["id"]: e["name"] for e in entries}

    def named(identifier: str) -> list[str]:
        table = plan_list.table_of(entries, identifier)
        label = identifier.rsplit(".", 1)[-1].casefold() in ("name", "title")
        return _said(question, [names.get(identifier, identifier), *([names.get(table, table)] if label else [])])

    key = changed[0]
    if key == "year":
        return bool(form["year"]) and bool(_said(question, [str(form["year"])]))
    if key == "month":
        return bool(form["month"]) and bool(_said(question, [language.load().months[form["month"] - 1]]))
    if key == "filters":
        new = [f for f in form["filters"] if f not in last["filters"]]
        return len(new) == 1 and len(form["filters"]) >= len(last["filters"]) and bool(_said(question, [new[0]["value"]]))
    if key == "split":
        return len(form["split"]) == 1 and bool(named(form["split"][0]))
    if key == "date":
        return bool(form.get("date")) and bool(named(form["date"]))
    return key == "column" and bool(named(form["column"]))


def _tokens(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[^\W_]+", text.casefold()):
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 2:
            word = word[:-1]
        out.append(word)
    return out


def _quoted(question: str, start: int, end: int) -> bool:
    left = question[:start].rstrip()[-1:]
    right = question[end:].lstrip()[:1]
    return (left, right) in (("\"", "\""), ("'", "'"), ("“", "”"), ("‘", "’"), ("«", "»"))


def _stem(word: str) -> str:
    """"billed" and "billing" are one word: the English endings -ed and -ing, then a final e."""
    for ending in ("ing", "ed"):
        if word.endswith(ending) and len(word) > len(ending) + 2:
            word = word[: -len(ending)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "ls":  # "shipped" is "ship"
                word = word[:-1]
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def _related(question: str, form: Mapping[str, Any]) -> list[str]:
    """Words of the question that are another ending of a word in a name the plan uses."""
    named = [form["column"], *form["split"], *(f["column"] for f in form["filters"])]
    stems = {_stem(t) for name in named for part in re.split(r"[.*]", name)
             for t in _tokens(" ".join(gm.words_of(part)))}
    return [w for w in re.findall(r"[^\W\d_]+", question) if _stem(_tokens(w)[0]) in stems]


def _said(text: str, words: Sequence[str]) -> list[str]:
    return [w for w in words if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text, re.IGNORECASE)]


def _personal(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any], forms: tuple[Any, Any]) -> list[str]:
    """The words that ask for a personal detail. "How many addresses" of a table that is called so asks for a number of its
    records, not for an address: a count is no personal value. Every other place where such a word stands still counts."""
    one = lambda name: wording.one(name, *forms).casefold()  # noqa: E731
    tables = {one(gm.words_of(x["table"].split(".")[-1])[-1]) for x in entries if x["kind"] == gm.TABLE}
    counted = [w for w in words["personal"] if one(w) in tables]
    rows = "|".join(re.escape(w) for w in words["operations"]["rows"])
    if counted:
        called = "|".join(re.escape(w) for w in counted)
        question = re.sub(rf"(?<![\w-])(?:{rows})\s+(?:of\s+)?(?:{called})(?![\w-])", " ", question, flags=re.IGNORECASE)
    return _said(question, words["personal"])


def _score(question: set[str], entry: Mapping[str, Any], table: str, explained: Sequence[str]) -> float:
    """How well the question's words name this entry. 0: not at all."""
    name = set(_tokens(" ".join(gm.words_of(entry["name"])) + " " + entry["name"]))
    own = set(_tokens(" ".join(gm.words_of(entry["id"].split(".")[-1].replace("*", " ")))))
    of_table = set(_tokens(table + " " + " ".join(gm.words_of(entry["table"]))))
    if entry["kind"] == gm.TABLE:
        return 4 * len(question & of_table) / max(len(of_table), 1)
    score = 3 * len(question & (name | own)) / max(len(name), 1)
    score += 2 * bool(explained) + 0.5 * bool(explained and entry["kind"] == gm.PRODUCT)  # "sales": a line's total first
    return score + (len(question & of_table) / max(len(of_table), 1) if score else 0)


def _after_different(question: str, thing: Mapping[str, Any], words: Mapping[str, Any]) -> str | None:
    """What follows "how many different <thing>" in the question; None: the question does not ask that."""
    said = plan_list.found(question, thing.get("name", ""))
    either = language.load().alternatives
    head = said and re.search(rf"\b(?:{either(words['operations'][gm.ROWS])})\s+(?:{either(words['operations'][gm.DIFFERENT])})"
                              rf"\s+{re.escape(said)}(?![\w-])", question, re.IGNORECASE)
    return question[head.end():] if head else None


def _distinct_table(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> str:
    """"how many different X" where X is a table with records and no column is called so: the count of its records."""
    found = [e["id"] for e in entries if e["kind"] == gm.TABLE and _after_different(question, e, words) is not None
             and not any(c["kind"] != gm.TABLE and c["group"] and c["role"] != gm.R_ID
                         and plan_list.found(plan_list.found(question, e["name"]), c["name"]) for c in entries)]
    return found[0] if len(found) == 1 else ""


def _have_keys(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """"how many different X have / placed a Y": the column of Y's records that points at X, with the joining words said -
    never all X. Y must be a table with several records per X over one link only."""
    if {op for op, group in words["operations"].items() if _said(question, group)} - {gm.ROWS, gm.DIFFERENT}:
        return {}
    either = language.load().alternatives
    tables = [e for e in entries if e["kind"] == gm.TABLE]
    out: dict[str, tuple[str, ...]] = {}
    for thing in tables:
        rest = _after_different(question, thing, words)
        if rest is None:
            continue
        for event in tables:
            identifier = event.get("many", {}).get(thing["id"])
            said = plan_list.found(rest, event["name"])
            if not said or thing["id"] in event.get("several_ways", ()) or not any(
                    e["id"] == identifier and e["role"] == gm.R_ID
                    and gm.DIFFERENT in (*e["operations"], *e["waiting"]) for e in entries):
                continue
            joined = re.match(rf"\s+(?:(?:{either(words['link_openers'])})\s+)?((?:(?:{either(words['link_words'])})\s+)+)"
                              rf"(?:(?:{either(words['link_articles'])})\s+)?{re.escape(said)}(?![\w-])", rest, re.IGNORECASE)
            if joined:
                out[identifier] = tuple(joined[1].split())
    return out


def _dropped_verbs(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                   joining: Sequence[str]) -> list[str]:
    """`plan_rules.unexplained_verbs` without the joining words of "how many different X have a Y": the link stands for them."""
    said = {w.casefold() for w in joining}
    return [v for v in plan_rules.unexplained_verbs(question, form, entries) if v.casefold() not in said]


def _per_words(question: str, per: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> tuple[str, ...]:
    """The words that the two steps account for: the parent thing's name and "value"."""
    name = next((e["name"] for e in entries if e["id"] == per), per)
    noun = set(_tokens(" ".join(gm.words_of(name))))
    found = [w for w in re.findall(r"[^\W\d_]+", question) if set(_tokens(w)) <= noun]
    return (*found, *_said(question.casefold(), words["figure_words"]), "per")


def only_adds(old: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]]) -> bool:
    """True: `new` differs from `old` only by words and meanings of the same entries. An entry more or less, a name gone, another
    role, operation or link: False."""
    was, now = {x["id"]: x for x in old}, {x["id"]: x for x in new}
    words = ("meaning", "row", "names")
    return was.keys() == now.keys() and all(
        all(k in now[i] and now[i][k] == v for k, v in was[i].items() if k not in words)
        and all(name in now[i].get("names", ()) for name in was[i].get("names", ())) for i in was)


def accepted(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
             words: Mapping[str, Any], bound: Sequence[str] = ()) -> tuple[str, ...] | None:
    """The model's plan under the same checks as a plan written by code. The words understood by the column's meaning, or
    None when something speaks against the plan."""
    known = {x["id"]: x for x in qp.listed(entries)}
    entry = known.get(form.get("column", ""))
    named = [*(f["column"] for f in form["filters"]), *form["split"]]
    if entry is None or any(n not in known and n not in (cg.YEAR, cg.MONTH) for n in named):
        return None
    explained = tuple(_said(question.casefold(), words["roles"].get(entry["role"], ())))
    per, its = _per(question, entries, words), form.pop("per", "")  # `its`: the two steps the model wrote
    noun = next((e["name"] for e in entries if e["id"] == its and e["kind"] == gm.TABLE), "")
    if not per and noun and form["operation"] in _SECOND and plan_list.found(question, noun):
        per = its  # the question names the thing; the sentence says "first added up for each ..."
    if per:
        if form["operation"] not in _SECOND or per not in entry.get("parents", ()) or entry["role"] not in _ADDED:
            return None
        form["per"] = per
        explained = (*explained, *_per_words(question, per, entries, words))
    event_words = _event_keys(question, entries, words).get(form.get("column", ""), ())
    rule_words = plan_rules.explained_verbs(question, form, entries)
    events = _have_keys(question, entries, words)
    if events and (form["column"] not in events or form["operation"] != gm.DIFFERENT):
        return None
    said_so = list(events.get(form["column"], ()))
    if form["operation"] == gm.ROWS and form["column"] == _distinct_table(question, entries, words):
        said_so += _said(question, words["operations"][gm.DIFFERENT])
    if uncovered_words(question, form, entries, words, (*explained, *bound, *said_so, *event_words, *rule_words)):
        return None
    if _dropped_verbs(question, form, entries, said_so) or plan_rules.date_problem(question, form, entries):
        return None
    checked = {**form, "split": form["split"] or [per]} if per else form
    against = [c for c in qp.checks(question, checked, entries, words) if c not in ("unused", "operation")]
    if against or _other_thing(question, form, entries, words, bound):
        return None
    asked = [op for op, group in words["operations"].items() if _said(question.casefold(), group)]
    ranking = bool(_said(question.casefold(), words["rank"]))
    if asked and form["operation"] not in asked and not (form["operation"] == gm.ROWS and ranking) \
            and not (form["operation"] == gm.DIFFERENT and event_words):
        return None
    return explained


def uncovered_words(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                    words: Mapping[str, Any], explained: Sequence[str] = ()) -> tuple[str, ...]:
    """The shared word accounting for code and dialogue: names, synonyms, operations, periods, and explained words."""
    form = plan_list.filled({"column": "", "operation": "", **form})
    entry = next((item for item in entries if item["id"] == form.get("column")), {})
    accounted = (*explained, *words["roles"].get(entry.get("role", ""), ()),
                 *_event_keys(question, entries, words).get(form.get("column", ""), ()),
                 *plan_rules.explained_verbs(question, form, entries), *_related(question, form))
    return tuple(word for word in qp.unused(question, form, entries, words, accounted) if word != qp.TWO_QUESTIONS)


def _named_groups(question: str, entries: Sequence[Mapping[str, Any]], usable: Sequence[Mapping[str, Any]],
                  words: Mapping[str, Any], taught: Mapping[str, Sequence[str]]) -> list[tuple[float, str]]:
    """The group columns the question names: the column's own words, a name of the layer, or its table's word for the column
    that labels the table."""
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    asked_words = set(_tokens(question))
    asked_stems = {_stem(w) for w in asked_words}
    named: list[tuple[float, str]] = []
    persons = {e["table"] for e in entries if e["kind"] != gm.TABLE
               and set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1])))) & set(words["person_words"])}
    for e in usable:
        if not e["group"]:
            continue
        column = set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1]))))
        of_table = set(_tokens(tables.get(e["table"], e["table"]) + " " + " ".join(gm.words_of(e["table"]))))
        naming = {"name"} if e["table"] in persons else {"name", "title"}  # a person's title names nobody
        label = bool(naming & column) and not column - naming - of_table - set(words["label_words"]) \
            or column <= (of_table | naming)
        own = column - {"name", "title", "label"} - of_table  # "zone_label" is also said "zone"
        if taught[e["id"]]:
            named.append((2.0, e["id"]))
        elif own and {_stem(w) for w in own} <= asked_stems:
            named.append((2.0, e["id"]))
        elif label and of_table and of_table <= asked_words:
            named.append((1.5, e["id"]))
        elif len(column) > 1 and gm.words_of(e["id"].split(".")[-1])[-1].casefold() in asked_words - of_table \
                and column & set(words["place_words"]):
            named.append((1.0, e["id"]))  # "by country": also the country an order was shipped to
    for table, name in tables.items():  # "customers": first and last name, or a contact's, are their name too
        if set(_tokens(name) + _tokens(" ".join(gm.words_of(table)))) & asked_words:
            mine = _name_columns(table, entries, words)
            if mine and mine[0] not in {i for _, i in named}:
                named.append((1.5, mine[0]))
    return named


def _words_of_column(identifier: str) -> set[str]:
    return set(_tokens(" ".join(gm.words_of(identifier.split(".")[-1]))))


def _name_columns(table: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> list[str]:
    """The column or two that NAME one row of `table`, of the columns a plan may use: its name or title, else its company
    or full name, else (opened names of persons) first and last name together, else the contact's name."""
    of_table = set(_tokens(table) + _tokens(" ".join(gm.words_of(table))))
    columns = {e["id"]: (_words_of_column(e["id"]) - of_table, e) for e in qp.listed(entries)
               if e["table"] == table and e["kind"] == gm.COLUMN and e["group"] is True}
    for extra in ((), words["label_words"]):
        found = [i for i, (mine, _) in columns.items()
                 if "name" in _words_of_column(i) and mine - set(extra) <= {"name"}]
        if found:
            return found[:1]
    person = {i: mine for i, (mine, e) in columns.items() if e["role"] == gm.R_PERSONAL and "name" in mine}
    both = [next((i for i, mine in person.items() if mine == {part, "name"}), "") for part in words["name_parts"]]
    if all(both):
        return both
    return [i for i, mine in person.items() if mine == {words["contact_word"], "name"}][:1]


def _amounts_of(thing: str, usable: Sequence[Mapping[str, Any]], entries: Sequence[Mapping[str, Any]]
                ) -> list[Mapping[str, Any]]:
    """The amounts that belong to one `thing` by the links the person may see (also over two steps), line values first."""
    parents = {e["id"]: tuple(e.get("parents", ())) for e in entries if e["kind"] == gm.TABLE}

    def belongs(table: str, steps: int = 3) -> bool:
        return table == thing or steps > 0 and any(belongs(p, steps - 1) for p in parents.get(table, ()))

    found = [e for e in usable if (_named_amount(e) or e["kind"] == gm.PRODUCT) and belongs(e["table"])]
    return sorted(found, key=lambda e: e["kind"] != gm.PRODUCT)


def _other_thing(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                 words: Mapping[str, Any], bound: Sequence[str]) -> bool:
    """A group column that stands for another thing than the one said: "by employee" is never each city of employees."""
    usable = qp.listed(entries)
    known = {e["id"]: e for e in usable}
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    taught = {e["id"]: tuple(said for said, _ in plan_list.mentions(question, e)) for e in usable}
    named = {identifier for _, identifier in _named_groups(question, entries, usable, words, taught)}
    asked_words = set(_tokens(question))
    asked_stems = {_stem(w) for w in asked_words}
    for identifier in form["split"]:
        e = known.get(identifier)
        if e is None or identifier in named:  # a year or a month, or what the question names
            continue
        noun = _tokens(tables.get(e["table"], e["table"]) + " " + " ".join(gm.words_of(e["table"])))
        if {_stem(w) for w in noun} & asked_stems and not any(plan_list.found(w, identifier.split(".")[-1]) for w in bound):
            return True
    return False


def _detail_of(entry: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]
               ) -> tuple[Mapping[str, Any] | None, set[str]]:
    """(the thing whose detail rows `entry`'s table holds, the words only the detail rows are called by), by the links: a
    table below another one that carries its name ("order details"), or is called rows of it and has no date of its own."""
    tables = {e["id"]: e for e in entries if e["kind"] == gm.TABLE}
    mine = tables.get(entry["table"])
    if mine is None:
        return None, set()

    def stems(table: Mapping[str, Any]) -> set[str]:
        return set(plan_list.stems(" ".join(gm.words_of(table["table"]))))

    row_words = set(plan_list.stems(" ".join((*words.get("row_words", ()), *words.get("part_row_words", ())))))
    dated = any(e["table"] == mine["table"] and e["role"] == gm.R_DATE for e in entries)
    above = [tables[p] for p in mine.get("parents", ()) if p in tables and p != mine["id"]]
    for thing in above:
        if stems(thing) < stems(mine):
            return thing, stems(mine) - stems(thing)
    if above and stems(mine) & row_words and not dated:
        return above[0], stems(mine)
    return None, set()


def other_figure(question: str, entry: Mapping[str, Any], words: Mapping[str, Any]) -> bool:
    """A money column with a name of its own (a freight, a tax) is not what a general word for money means: it is offered
    only where its name or a learnt word for it is said."""
    if entry["kind"] != gm.COLUMN or entry["role"] != "amount" or not _said(question, words["roles"].get("amount", ())):
        return False
    own = set(plan_list.stems(" ".join(gm.words_of(entry["id"].split(".")[-1].replace("*", " ")))))
    general = [*words["figure_words"], *words["roles"]["amount"], *words.get("money_qualifiers", ()),
               *gm.words_of(entry["table"])]
    said = set(plan_list.stems(question))
    return bool(own - set(plan_list.stems(" ".join(general)))) and not own & said \
        and not plan_list.mentions(question, entry)


def fit(question: str, plans: Sequence[tuple[Mapping[str, Any], tuple[str, ...]]], entries: Sequence[Mapping[str, Any]],
        words: Mapping[str, Any]) -> list[tuple[Any, tuple[str, ...]]]:
    """The readings that may be buttons, for every way that offers buttons: no other money column in the place of the
    figure asked, one average where each group is one record, and no detail rows where the thing itself can be read."""
    known = {e["id"]: e for e in qp.listed(entries)}
    kept: list[tuple[Any, tuple[str, ...]]] = []
    for form, explained in plans:
        entry = known.get(form["column"])
        if entry is None:
            kept.append((form, explained))
            continue
        if other_figure(question, entry, words):
            continue
        split = form["split"]
        if form["operation"] == gm.OP_AVG and split and not form["top"] and not form.get("per") \
                and entry["kind"] != gm.TABLE and all(\
                c.rsplit(".", 1)[0] == entry["table"] and "name" in _words_of_column(c) for c in split):
            form = {**form, "split": []}  # the average over records grouped by record would only list them
        kept.append((form, explained))
    said = set(plan_list.stems(question))

    def own_words(identifier: str) -> set[str]:
        entry = known[identifier]
        return set(plan_list.stems(" ".join(gm.words_of(identifier.split(".")[-1])))) \
            - set(plan_list.stems(" ".join(gm.words_of(entry["table"]))))

    def stands_for(other: Mapping[str, Any], form: Mapping[str, Any]) -> bool:
        """`other` reads the thing itself where `form` reads detail rows."""
        mine, theirs = known.get(form["column"]), known.get(other["column"])
        if mine is None or theirs is None or other["operation"] != form["operation"]:
            return False
        thing, only = _detail_of(mine, entries, words)
        if thing is None or only & said or theirs["table"] not in mine_parents(mine):
            return False
        if mine["kind"] == gm.TABLE:
            return theirs["kind"] == gm.TABLE and theirs["id"] == thing["id"]
        return theirs["kind"] != gm.TABLE and bool(own_words(form["column"]) & own_words(other["column"]))

    def mine_parents(entry: Mapping[str, Any]) -> set[str]:
        return {known[p]["table"] for p in next((e.get("parents", ()) for e in entries
                                                  if e["kind"] == gm.TABLE and e["table"] == entry["table"]), ())
                if p in known}

    return [(form, explained) for form, explained in kept if not any(stands_for(other, form) for other, _ in kept)]


def detail_rows(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                words: Mapping[str, Any]) -> str:
    """The name of the thing the question says where the reading reads its detail rows instead; else ""."""
    entry = {e["id"]: e for e in qp.listed(entries)}.get(form["column"])
    if entry is None:
        return ""
    thing, only = _detail_of(entry, entries, words)
    said = set(plan_list.stems(question))
    if thing is None or only & said or not set(plan_list.stems(" ".join(gm.words_of(thing["table"])))) <= said:
        return ""
    return thing["name"]


def candidates(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
               words: Mapping[str, Any], why: list[tuple[str, dict[str, str]]] | None = None, read: Sequence[str] = (),
               named_by_column: Sequence[Sequence[Mapping[str, Any]]] = ()) -> list[tuple[dict[str, Any], tuple[str, ...]]]:
    """Plans written by code for this question, best first, each with the words understood by the column's meaning. Only
    plans no check speaks against are returned. `values`: (column id, stored value) the person may see and the question says.
    `read`: words bound to an entry by the word step."""
    found = _candidates(question, entries, values, words, why, read, named_by_column)
    for entry in qp.listed(entries):
        # only where nothing was read, or the only group is the records of the figure itself
        if entry["role"] not in (gm.R_AMOUNT, gm.R_PRICE, gm.R_QUANTITY) \
                or any(set(form["split"]) - {entry["table"]} for form, _ in found):
            continue
        for name in (entry["name"], " ".join(gm.words_of(entry["id"].split(".")[-1]))):
            # "the biggest sale by revenue": "by <the figure itself>" is no group
            without = re.sub(rf"(?<![\w-])by (?=(?:the )?{re.escape(name)}(?![\w-]))", "", question, flags=re.IGNORECASE)
            if without != question:
                own = [(form, said) for form, said in _candidates(without, entries, values, words, None, read,
                                                                  named_by_column)
                       if form["column"] == entry["id"] and not form["split"]]
                if own:
                    return own
    return found


def _candidates(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
                words: Mapping[str, Any], why: list[tuple[str, dict[str, str]]] | None,
                read: Sequence[str], named_by_column: Sequence[Sequence[Mapping[str, Any]]]
                ) -> list[tuple[dict[str, Any], tuple[str, ...]]]:
    usable = qp.listed(entries)
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    text = question.casefold()
    asked_words = set(_tokens(question))
    asked_stems = {_stem(w) for w in asked_words}
    asked = plan_rules.asked_operations(question, usable, words)
    events = _have_keys(question, entries, words)
    distinct = "" if events else _distinct_table(question, entries, words)
    if events or distinct:
        asked = [gm.DIFFERENT] if events else [gm.ROWS]
    years = [int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", question)]
    months = [n for n, name in enumerate(language.load().months, 1) if _said(text, [name])]
    ranking = bool(_said(text, words["rank"]))
    splitting = ranking or bool(_said(text, words["split"]))
    top = 0
    if ranking:
        top = plan_rules.ranked_number(question, words) \
            or next((int(n) for n, group in words["numbers"].items() if _said(text, [n, *group])), 1)
    # group columns the question names: the column's own words, or its table for the column that labels the table
    # the names of the layer somebody taught (AI, use, admin): they work without a running model
    taught = {e["id"]: tuple(said for said, _ in plan_list.mentions(question, e)) for e in usable}
    named = _named_groups(question, entries, usable, words, taught)
    named.sort(key=lambda item: -item[0])
    if set(asked) & {gm.OP_MAX, gm.OP_MIN} and text.lstrip().startswith("what") and not _said(text, words["split"]):
        things = {e["id"] for e in usable if e["kind"] == gm.TABLE}
        named = [n for n in named if n[1] not in things]  # "what was the largest payment": the thing measured is no group
    # "the highest invoice total": the largest value of the column Total - its name, not a sum and not groups
    for e in usable:
        noun = " ".join(_tokens(" ".join(gm.words_of(e["table"]))))
        if noun and _tokens(" ".join(gm.words_of(e["id"].split(".")[-1]))) == ["total"] and re.search(
                rf"\b(?:{language.load().alternatives(words['rank_by_group'])}) {re.escape(noun)} total\b", " ".join(_tokens(question))):
            asked, named, ranking, splitting, top = [gm.OP_MAX], [], False, False, 0
            break
    if ranking and not named and asked and not _said(text, words["split"]) and set(asked) - {gm.OP_SUM} in ({gm.OP_MAX}, {gm.OP_MIN}):
        ranking = splitting = False
        top = 0

    # a question the core would answer with another figure: no reading at all, and the reason
    per = _per(question, entries, words)
    if per:  # "per order" names the two steps, not a split
        noun = set(_tokens(" ".join(gm.words_of(tables.get(per, per)))))
        rest = re.sub(r"\bper (\w+)", lambda m: " " if set(_tokens(m.group(1))) <= noun else m.group(), text)
        splitting = ranking or bool(_said(rest, words["split"]))
    products = {e["table"] for e in usable if e["kind"] == gm.PRODUCT}
    # "which customer had the highest total": the sum per group, the largest one first - "highest" is the rank here
    by_group = bool(named) and re.match(r"\s*(?:which|what)\b", text) is not None and bool(_said(text, words["rank_by_group"]))
    if by_group and not per:
        ranking = splitting = True
        top = top or plan_rules.ranked_number(question, words) \
            or next((int(n) for n, group in words["numbers"].items() if _said(text, [n, *group])), 1)
        asked = [op for op in asked if op not in (gm.OP_MAX, gm.OP_MIN)]

    said_tables = {e["table"] for e in entries if e["kind"] == gm.TABLE
                   and set(_tokens(" ".join(gm.words_of(e["name"])))) <= asked_words}
    amounts = collections.Counter(e["table"] for e in usable if _named_amount(e) and e["kind"] != gm.PRODUCT)
    if gm.OP_SUM in asked and len(asked) > 1 and any(
            e["table"] in said_tables and _tokens(" ".join(gm.words_of(e["id"].split(".")[-1]))) == ["total"] for e in usable):
        asked = [op for op in asked if op != gm.OP_SUM]  # "the highest invoice total": Total is the column's name
    deductions = set(words["deduction_words"]) - asked_words
    ranked = []
    event_keys = _event_keys(question, entries, words)
    for e in usable:
        if events and e["id"] not in events:
            continue  # "different X that have a Y" is nothing else
        if per:  # the totals of a parent thing: only what is added up per line below it
            if per not in e.get("parents", ()) or e["role"] not in _ADDED or \
                    (e["kind"] != gm.PRODUCT and e["table"] in products):
                continue
            ranked.append((_score(asked_words, e, tables.get(e["table"], e["table"]), ()) + (e["kind"] == gm.PRODUCT), e,
                           _per_words(question, per, entries, words)))
            continue
        if e["kind"] == gm.COLUMN and deductions & set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1])))):
            continue  # what is taken off a figure is never offered in its place
        explained = (*_said(text, words["roles"].get(e["role"], ())), *events.get(e["id"], ()))
        only = _named_amount(e) and e["table"] in said_tables and amounts[e["table"]] == 1 and e["kind"] != gm.PRODUCT \
            and bool(set(asked) & set(_SECOND)) and not named
        if e["kind"] != gm.TABLE:  # the table's name alone names no column of it
            own = set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1].replace("*", " ")))))
            of_table = set(_tokens(tables.get(e["table"], e["table"]) + " " + " ".join(gm.words_of(e["table"]))))
            mine = {_stem(w) for w in own - of_table}  # one shared word of a long name ("order") names nothing
            named_itself = len(mine & asked_stems) * 2 > len(mine)
            # "units on order", "units in stock": a state, never what a word like "sold" means by itself
            if e["id"] not in event_keys and not named_itself and not only and not plan_rules.learnt_said(question, e) \
                    and not taught[e["id"]] and (not explained or {"on", "in"} & own):
                continue
        score = _score(asked_words, e, tables.get(e["table"], e["table"]), explained)
        verbs = plan_rules.learnt_said(question, e) if e["kind"] == gm.TABLE or e["role"] != gm.R_DATE else []
        if verbs:  # "sold", "paid": what was said to happen names the table or the amount
            score += 3
        if taught[e["id"]]:
            score, explained = score + 3, (*explained, *taught[e["id"]])
        if score > 0:
            ranked.append((score, e, explained))
    ranked.sort(key=lambda item: -item[0])
    dear = rb.price_asked(question)
    if dear:  # "most expensive": the price of the thing that is named, never another figure
        forms = []
        for _, column in named:
            mine = _name_columns(plan_list.table_of(entries, column), entries, words)
            split = mine if column in mine else [column]
            for e in usable:
                if e["kind"] == gm.COLUMN and e["role"] == gm.R_PRICE and e["table"] == plan_list.table_of(entries, column) \
                        and gm.OP_MAX in e["operations"]:
                    form = {"operation": gm.OP_MAX, "column": e["id"], "filters": [], "split": split,
                            "year": years[0] if years else 0, "month": months[0] if months and years else 0, "top": top or 1,
                            "words_not_understood": [], "sure": "no"}
                    said = (*dear, *_said(text, words["rank"]), *words["roles"].get(gm.R_PRICE, ()))
                    if not values and form not in forms and not qp.unused(question, form, entries, words, said):
                        forms.append(form)
        if not forms and why is not None:
            why[:] = [("PLAN-SAY-NO-PRICE", {})]
        return [(form, ()) for form in forms]
    if asked == [gm.SHARE] and named:
        group = next(e for e in usable if e["id"] == named[0][1])
        # nothing else is named: no figure, no other table than the group's own
        if all(e["group"] and e["kind"] != gm.TABLE or e["kind"] == gm.TABLE and e["table"] == group["table"]
               for _, e, _ in ranked):
            ranked = [(1.0, e, ()) for e in plan_rules.shared_out(usable, group["id"])]

    by_column: dict[str, list[str]] = collections.defaultdict(list)
    for column, value in values:
        by_column[value.casefold()].append(column)

    out: list[tuple[float, dict[str, Any], tuple[str, ...]]] = []
    seen: list[dict[str, Any]] = []
    blocked_verbs: list[str] = []
    for score, entry, explained in ranked:
        allowed = (*entry["operations"], *entry["waiting"])
        if per:
            operations = [op for op in asked if op in _SECOND] if gm.OP_SUM in allowed else []
        elif by_group and not asked:
            own = bool(named) and entry["table"] == plan_list.table_of(entries, named[0][1])
            # the total of each group; one record only where it is asked, or as well where the records are named
            one = [gm.OP_MAX] if gm.OP_MAX in allowed else []
            total = [gm.OP_SUM] if gm.OP_SUM in allowed else []
            operations = [gm.ROWS] if entry["kind"] == gm.TABLE else \
                one if rb.single_record(question) else \
                [*total, *(one if rb.records_named(question, entry["table"], words) else ())] if total else one if own else []
        elif entry["id"] in event_keys:
            operations = [gm.DIFFERENT]
        elif entry["kind"] == gm.TABLE:
            if asked == [gm.SHARE]:  # the share of the records
                operations = [gm.SHARE] if gm.SHARE in allowed else []
            else:
                operations = [gm.ROWS] if not asked or gm.ROWS in asked or ranking else []
        else:
            operations = [op for op in asked if op in allowed and op != gm.ROWS]
            if not asked and gm.OP_SUM in allowed:
                operations = [gm.OP_SUM]
        # one filter per value said; a value stored in several columns gives one reading per column (own table first)
        filters: list[list[dict[str, str]]] = [[]]
        for value, columns in by_column.items():
            stored = next(v for _, v in values if v.casefold() == value)
            columns = sorted(columns, key=lambda c: (c.rsplit(".", 1)[0] != entry["table"], c))
            filters = [[*found, {"column": c, "value": stored}] for found in filters for c in columns
                       if c not in {f["column"] for f in found}][: len(columns) * 2]
        for meant in named_by_column:  # a yes/no or number column the question names: one reading per column
            meant = sorted(meant, key=lambda c: (c["column"].rsplit(".", 1)[0] != entry["table"], c["column"]))
            filters = [[*found, dict(c)] for found in filters for c in meant
                       if c["column"] not in {f["column"] for f in found}][: len(meant) * 2]
        for operation in operations:
            splits: list[list[str]] = [[]]
            if splitting:
                units = [u for u in (cg.YEAR, cg.MONTH) if _said(text, [u])]
                mine = [i for _, i in named if i != entry["id"] and not (entry["kind"] == gm.TABLE and
                                                                         i.rsplit(".", 1)[0] == entry["id"]
                                                                         and i.split(".")[-1].casefold() in ("name", "title"))]
                splits = [[u] for u in units[-1:]]
                if not splits:  # a thing called by its name: split by all the columns of the name, never by one of two
                    for i in mine[: int(words.get("splits_tried", 3))]:
                        whole = _name_columns(i.rsplit(".", 1)[0], entries, words)
                        split = whole if i in whole else [i]
                        if split not in splits and not (entry["kind"] == gm.TABLE and i in whole
                                                        and i.rsplit(".", 1)[0] == entry["id"]):
                            splits.append(split)
                if not splits:
                    continue  # a split the question asks for and no column for it
            for split in splits:
                for chosen in filters:
                    date_column, two_dates = plan_rules.date_choice(question, entries, entry["id"])
                    if two_dates:
                        if why is not None and not why:
                            names = [e["name"] for e in entries if e["role"] == gm.R_DATE
                                     and e["table"] in (entry["table"], *entry.get("parents", ()))]
                            why.append(("PLAN-SAY-WHICH-DATE", {"dates": ", ".join(names)}))
                        continue
                    form = {"operation": operation, "column": entry["id"], "filters": chosen, "split": split,
                            "year": years[0] if years else 0, "month": months[0] if months and years else 0,
                            "top": top if split else 0, "words_not_understood": [], "sure": "no",
                            **({"date": date_column} if date_column else {}), **({"per": per} if per else {})}
                    form = plan_rules.own_column(question, form, entries)
                    if operation == gm.SHARE and not (split or chosen):
                        continue  # a share is of a group or of a condition
                    if form in seen or any(f["column"] == entry["id"] for f in chosen):
                        continue
                    unexplained = _dropped_verbs(question, form, entries, events.get(form["column"], ()))
                    if unexplained:
                        blocked_verbs.extend(unexplained)
                        continue
                    if plan_rules.date_problem(question, form, entries) \
                            or plan_rules.misplaced(question, form, entries, values):
                        continue
                    seen.append(form)
                    if by_group:
                        explained = (*explained, *_said(text, words["rank_by_group"]), *rb.single_record(question))
                    split_names = tuple(w for i in (*split, *(f["column"] for f in chosen)) for w in taught.get(i, ()))
                    event_words = event_keys.get(form["column"], ())
                    rule_words = plan_rules.explained_verbs(question, form, entries)
                    said_so = _said(text, words["operations"][gm.DIFFERENT]) if entry["id"] == distinct else []
                    if qp.unused(question, form, entries, words,
                                 (*explained, *said_so, *split_names,
                                  *(w for w in read if not w.casefold().endswith("ed")), *event_words, *rule_words,
                                  *_related(question, form))):
                        continue
                    # "unused" is judged above, with the words the meaning explains; "operation" below
                    checked = {**form, "top": form["top"] or 1} if by_group else form
                    checked = {**checked, "split": [per]} if per else checked  # "per order" is in the two steps
                    if [c for c in qp.checks(question, checked, entries, words) if c not in ("unused", "operation")]:
                        continue
                    if asked and operation not in asked and not (operation == gm.ROWS and ranking) \
                            and not (operation == gm.DIFFERENT and event_words) and not by_group:
                        continue
                    weight = score + 0.1 * sum(f["column"].rsplit(".", 1)[0] == entry["table"] for f in chosen)
                    out.append((weight, form, (*explained, *split_names)))
    out.sort(key=lambda item: -item[0])
    if named_by_column:  # "films with a rental duration of 7": the thing said by its whole name, never a table that shares a word
        stems = {_stem(w) for w in asked_words}
        whole = {e["id"] for e in usable if e["kind"] == gm.TABLE
                 and any({_stem(w) for w in _tokens(n)} <= stems for n in (
                     " ".join(gm.words_of(e["table"])), *(name for name, _ in plan_list.every_name(e))))}
        if whole:
            out = [item for item in out if item[1]["operation"] != gm.ROWS or item[1]["column"] in whole]
    # "the best customers", "... by total amount": no figure is named - every amount of the thing is a button, never at once
    things = [i.rsplit(".", 1)[0] for _, i in named if i in _name_columns(i.rsplit(".", 1)[0], entries, words)]
    if not out and ranking and things and not per and set(asked) <= {gm.OP_SUM}:
        amounts = _amounts_of(things[0], usable, entries)
        waiting = [e for e in amounts if e["kind"] == gm.PRODUCT and gm.OP_SUM in e["waiting"]]
        if waiting and why is not None and not why:  # price times quantity wants its Yes: said, never another amount for it
            why.append(("PLAN-SAY-NOT-CONFIRMED", {"word": waiting[0]["name"].capitalize()}))
        for e in () if waiting else amounts:
            if gm.OP_SUM not in e["operations"]:
                continue
            form = {"operation": gm.OP_SUM, "column": e["id"], "filters": [], "split": _name_columns(things[0], entries, words),
                    "year": years[0] if years else 0, "month": months[0] if months and years else 0, "top": top or 1,
                    "words_not_understood": [], "sure": "no"}
            if not values and not qp.unused(question, form, entries, words, tuple(words["figure_words"])):
                out.append((0.0, form, ()))
    # "total" with nothing named: every amount that can be added up is asked back, never a refusal
    if not out and not per and not splitting and gm.OP_SUM in asked and "total" in asked_words:
        for e in usable:
            if not _named_amount(e) or gm.OP_SUM not in (*e["operations"], *e["waiting"]):
                continue
            form = {"operation": gm.OP_SUM, "column": e["id"], "filters": [], "split": [], "year": years[0] if years else 0,
                    "month": months[0] if months and years else 0, "top": 0, "words_not_understood": [], "sure": "no"}
            if not values and not [c for c in qp.checks(question, form, entries, words) if c != "operation"]:
                out.append((0.0, form, ()))
    if not out and per and why is not None:
        why.append(("PLAN-SAY-PER-WHOLE", {"table": tables.get(per, per)}))
    if not out and blocked_verbs and why is not None and not why:
        why.append(("PLAN-SAY-WORD-LEFT", {"words": ", ".join(dict.fromkeys(blocked_verbs))}))
    # "payment amount": where the question names the table of a reading, a column of another table that only the meaning of a
    # word reached ("replacement cost" of films) is no second reading
    def in_named(form: Mapping[str, Any]) -> bool:
        own = plan_list.table_of(entries, form["column"])
        table = tables.get(own, form["column"])
        groups = {t for s in form["split"] if s.rsplit(".", 1)[0] != own  # "for each product"
                  for t in _tokens(tables.get(s.rsplit(".", 1)[0], ""))}
        return bool(set(_tokens(table)) & (asked_words - groups))

    if any(in_named(form) for _, form, _ in out):
        out = [item for item in out if in_named(item[1]) or not item[2]]
    return [(form, explained) for _, form, explained in out]


def _named_amount(entry: Mapping[str, Any]) -> bool:
    """An amount by its name or declared type; one that only has decimals is never taken as "the amount" of a table."""
    return entry["role"] == "amount" and entry.get("basis") != "facts"


def _tied(out: Any) -> int:
    """How many rows share the first place of an answer; 0 = no tie."""
    return next((int(dict(n.values)["count"]) for n in out.answer_notes if n.kind == "tie"), 0)


def _told(form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], said: str, tied: int = 0) -> str:
    """The statement above a follow-up's answer; what was kept and noted stands on its own line behind it."""
    rest = said.removeprefix(qp.sentence(form, entries)).strip()
    return "\n".join(x for x in (qp.two_lines(*qp.lines(form, entries, told=True, tied=tied)), rest) if x)


class PlanWay:
    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.waiting: tuple[int, str] = (0, "")  # (how often, who) a question came before the list was read
        self._kept: list[list[dict[str, Any]]] = []  # the lists offered for reading in advance, the newest last
        self._pending: collections.OrderedDict[tuple[str, str], _Pending] = collections.OrderedDict()
        self._confirmed: collections.OrderedDict[tuple[str, str], followup.Confirmed] = collections.OrderedDict()
        self._direct: collections.OrderedDict[tuple[str, str], _Direct] = collections.OrderedDict()
        # the last question of a conversation that got no reading: a sentence continuing it gets the same answer
        self._refused: collections.OrderedDict[tuple[str, str], Any] = collections.OrderedDict()

    def _set(self, key: str) -> Any:
        return self.engine._service.engine_setting("answer", key)  # noqa: SLF001

    def _ai(self, choice: str, key: str) -> Any:
        """What the admin chose on the AI page (`ai.<choice>`), else the engine setting `key`."""
        from autorag.engine.ai_path import stored_choice

        value = stored_choice(self.engine._service, choice)  # noqa: SLF001
        return self._set(key) if value is None else value

    def _mode(self) -> str:
        """The thinking for this question: the admin's, or the user's own where the admin lets users choose (never above
        the highest level)."""
        own, planner = getattr(self.engine._tls, "thinking", None), getattr(self.engine._tls, "planner", None)  # noqa: SLF001
        if own and planner is not None:
            settings = planner.thinking()
            if settings.may_choose:
                return _OWN_MODE[settings.policy.effective(own)]
        return str(self._ai("plan_thinking", "question_plan_thinking"))

    def applies(self, out: Any, question: str = "", principal_id: str = "") -> bool:
        if out.message_id is None:
            return False
        if out.message_id in set(self._set("question_plan_after")):
            return True
        # "top 5 products": the only number is bound to a rank word, so the reading may say it
        if out.message_id == "MSG-SEM-01" and question and plan_rules.only_ranked_numbers(question, qp.words_of_the_app(
                self.engine._service)):  # noqa: SLF001
            return True
        # "shipped in 2005": the figure of the state "Shipped" could not be checked; the date of shipping may still be offered
        if out.message_id != "MSG-SEM-01" or not question:  # answer_verifier.MSG_REFUSED
            return False
        entries = self._listing(self.engine.catalogue_now(), principal_id)
        return any(plan_rules.said_as_event(question, w, entries) for w in set(re.findall(r"[^\W\d_]+", question)))

    def applies_by_column(self, out: Any, question: str, principal_id: str) -> bool:
        """A number of the question that is the value of a column ("5-star") was not confirmed as a figure: read it."""
        if out.message_id not in set(self._set("question_plan_after_column")):
            return False
        catalogue = self.engine.catalogue_now()
        if not catalogue.entries:
            return False
        self.engine._tls.catalogue, self.engine._tls.ask_members = catalogue, None  # noqa: SLF001
        return bool(self._named_by_column(catalogue, self._listing(catalogue, principal_id), question, principal_id,
                                          qp.words_of_the_app(self.engine._service)))  # noqa: SLF001

    # ---- offer -------------------------------------------------------------------------------------------------------------

    def _listing(self, catalogue: Any, principal_id: str) -> list[dict[str, Any]]:
        """The catalogue cut by this person's rights, before anything else looks at it."""
        e = self.engine
        source = catalogue.source_id
        known: dict[tuple[str, str], bool] = {}

        def allowed(table: str, column: str) -> bool:
            if (table, column) not in known:
                paths = [p + (f"/{column}" if column else "") for p in mb.table_paths((table,), source)]
                known[table, column] = e._gate.check(principal_id, tuple(paths)).allowed  # noqa: SLF001
            return known[table, column]

        return cg.Listing(self._with_many(catalogue, self._with_parents(catalogue, cg.listing(catalogue, allowed))), catalogue)

    @staticmethod
    def _with_parents(catalogue: Any, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each entry with the tables its rows belong to by a link the person may see (an order line belongs to an order)."""
        seen = {e["id"] for e in entries}
        for entry in entries:
            entry["parents"] = tuple(dict.fromkeys(
                link.parent_table for link in getattr(catalogue.model, "links", ())
                if link.accepted and not link.private and link.child_table == entry["table"] and link.parent_table in seen))
        return entries

    @staticmethod
    def _with_many(catalogue: Any, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each table with the parents of which it holds several rows per record, by the link counts of the layer."""
        seen = {e["id"] for e in entries}
        several = [(link.table, link.to.rsplit(".", 1)[0], f"{link.table}.{link.column}")
                   for link in getattr(catalogue, "layer", ())
                   if link.kind == gm.LINK and link.count == "many-to-one" and link.state != "rejected"]
        for entry in entries:
            entry["many"] = {parent: column for table, parent, column in several
                             if table == entry["table"] and column in seen and parent in entry["parents"]}
            entry["several_ways"] = tuple(p for p in entry["many"]  # two columns of this table point at the same parent
                                          if len({c for t, q, c in several if (t, q) == (entry["table"], p)}) > 1)
        return entries

    def _everything(self, catalogue: Any) -> list[dict[str, Any]]:
        """The whole catalogue: used only to hold back a substitute, never shown and never named."""
        return self._with_parents(catalogue, cg.listing(catalogue, lambda table, column: True))

    def _values(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], question: str,
                principal_id: str) -> list[tuple[str, str]]:
        """(column id, stored value) of the values the question says, read with this person's rights and row rules."""
        columns = {d.id: f"{d.table}.{d.column}" for d in catalogue.model.dimensions}
        lowered = question.lower()
        marker = vs.QUESTION.set(question)
        try:
            members = self.engine._ask_back._members(principal_id)  # noqa: SLF001 - live exact lookup uses this sentence
        finally:
            vs.QUESTION.reset(marker)
        found = [(columns.get(dim, dim), value) for dim, value in members
                 if value.casefold() in lowered and language.may_stand(value, question, lowered)
                 and _said(question, [value])]
        # a value inside a longer value said ("York" in "New York") is that longer value only
        kept = [(c, v) for c, v in found
                if not any(v.casefold() != other.casefold() and v.casefold() in other.casefold() for _, other in found)
                and not plan_rules.said_as_event(question, v, entries)]
        for entry in entries:  # a stored value said is never taken as a word that only says where the data lies
            entry["said_values"] = tuple(v for c, v in kept if c == entry["id"])
        return kept

    def _named_by_column(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], question: str, principal_id: str,
                         words: Mapping[str, Any]) -> list[list[dict[str, Any]]]:
        """The yes/no and number columns this person may see that the question names (`open_filter`)."""
        types = {f"{e.table}.{e.column}": e.column_type for e in catalogue.entries if getattr(e, "kind", "") == gm.COLUMN}
        if not types:
            return []
        layer = {d.id: f"{d.table}.{d.column}" for d in catalogue.model.dimensions}
        stored: dict[str, list[str]] = collections.defaultdict(list)
        for dimension, value in self.engine._ask_back._members(principal_id):  # noqa: SLF001
            stored[layer.get(dimension, dimension)].append(value)
        return open_filter.conditions(question, entries, types, stored, words,
                                      gm.Settings.read(self.engine._service))  # noqa: SLF001

    def _placed(self, catalogue: Any, form: Mapping[str, Any], values: Sequence[tuple[str, str]],
                known: Mapping[str, Mapping[str, Any]], principal_id: str, kept: Sequence[str] = (),
                question: str = "") -> tuple[list[dict[str, Any]], list[tuple[str, dict[str, str]]]]:
        """The rule of the filters for a reading (`AnswerEngine.places_of`). No form, why: the reading may not be shown.
        One form: it may. Several: a value stands in several places; one complete reading for each, nearest first, and the
        person chooses. `kept`: columns of the confirmed reading a follow-up continues (chosen by the person before)."""
        e = self.engine
        form = dict(form)
        e._tls.catalogue = catalogue  # noqa: SLF001 - the links and columns the places are looked up over
        entry = known.get(form["column"])
        if entry is None or not form["filters"]:
            return [form], []
        counted = entry["table"]
        layer = {d.id: f"{d.table}.{d.column}" for d in catalogue.model.dimensions}
        unlisted = [(dim, value) for dim, value in e._ask_back._members(principal_id) if dim not in layer]  # noqa: SLF001
        notes: list[tuple[str, dict[str, str]]] = []
        forms = [form]
        for place, chosen in enumerate(form["filters"]):
            if chosen.get("kind"):  # its column is named by the question: nothing to place
                continue
            said = chosen["value"].casefold()
            listed = {c for c, v in values if v.casefold() == said}
            other = {dim for dim, v in unlisted if v.strip().casefold() == said}
            meant = plan_rules.meant_columns(question, sorted(listed | other), list(known.values()), counted)
            own, places = e.places_of(set(meant), counted)
            if own and chosen["column"] not in places and len(places) == 1:
                column = places[0].rsplit(".", 1)[-1]
                return [], [("PLAN-SAY-NOT-IN-LAYER", {"column": column})] if set(places) <= other else []
            if chosen["column"] in kept and chosen["column"] in places:
                places = [chosen["column"]]
            if not places or len(places) == 1 and chosen["column"] != places[0]:
                return [], []
            if question and not language.phrase_spans(question, [chosen["value"]]):
                places = [c for c in places if not e.few_persons(c, chosen["value"], principal_id)]
                if not places:
                    return [], []
            usable = [c for c in places if c in known]
            if not usable:
                return [], [("PLAN-SAY-NOT-IN-LAYER", {"column": places[0].rsplit(".", 1)[-1]})]
            for left in places:
                if left not in usable:
                    notes.append(("PLAN-SAY-VALUE-ALSO", {"value": chosen["value"], "places": self._named(left, known)}))
            forms = [{**f, "filters": [{**x, "column": c} if i == place else x for i, x in enumerate(f["filters"])]}
                     for f in forms for c in usable]
            name = usable[0].rsplit(".", 1)[-1]
            if not own and len(places) == 1 and e._own_closed(counted, {name.casefold()}, principal_id):  # noqa: SLF001
                table = known.get(counted, {}).get("name", counted)
                notes.append(("PLAN-SAY-OWN-CLOSED", {"column": name, "table": table}))
        return forms, notes

    @staticmethod
    def _named(column: str, known: Mapping[str, Mapping[str, Any]]) -> str:
        table, _, name = column.rpartition(".")
        return get_message("PLAN-SAY-OF", column=known.get(column, {}).get("name", name),
                           table=known.get(table, {}).get("name", table))

    def _loose(self, question: str, principal_id: str, catalogue: Any, entries: Sequence[Mapping[str, Any]],
               words: Mapping[str, Any], values: list[tuple[str, str]], spelling: dict[str, str], taken: str
               ) -> tuple[str, list[tuple[str, str]] | None]:
        """`loose_values`: the question with each loosely said value written as it is stored (noted in `spelling`). Values are
        those this person may see. Where several fit, `_offer_values` is told and `taken` says which one this pass reads.
        (question, None): more fit than buttons stand."""
        members = self.engine._ask_back._members(principal_id)  # noqa: SLF001
        layer = {d.id: f"{d.table}.{d.column}" for d in catalogue.model.dimensions}
        stored = [value for _, value in members]
        never = (*self._set("ask_back_never_correct_words"), *self._set("condition_words"))
        done: list[str] = []
        left_over = len(question.split())
        while left_over > 0:
            left = read_words.unknown(question, entries, [v for _, v in values] + done, words)
            found = loose_values.find(question, left, stored, never,
                                      int(self._set("ask_back_typo_min_letters_single_word")),
                                      int(self._set("read_words_spelling_letters")))
            if found is None:
                break
            start, end, fits = found
            few = {v for v in fits if all(self.engine.few_persons(layer.get(d, d), v, principal_id)
                                          for d, held in members if held == v)}
            if few:  # read as if the data did not hold it
                stored = [v for v in stored if v not in few]
                continue
            left_over -= 1
            if len(fits) > 1:
                if len(fits) > int(self._set("question_plan_choices")) or getattr(self.engine._tls, "fits", []) not in ([], fits):  # noqa: SLF001
                    return question, None
                self.engine._tls.fits = fits  # noqa: SLF001
            value = taken if taken in fits else fits[0]
            typed = question[start:end]
            if typed == value:  # it stands as stored already and nothing reads it
                break
            if loose_values.inside(typed, value) and not _quoted(question, start, end):
                self.engine._tls.parts = [*getattr(self.engine._tls, "parts", []), (typed, tuple(fits))]  # noqa: SLF001
            spelling[typed] = value
            done.append(value)
            question = question[:start] + value + question[end:]
            values = self._values(catalogue, entries, question, principal_id)
            values = [(c, v) for c, v in values if v not in done or not self.engine.few_persons(c, v, principal_id)]
        return question, values

    def _sayable(self, target: Mapping[str, Any], said: str, principal_id: str) -> bool:
        """refuse37: a saved meaning names no value the person did not type in full (`said`) and that too few people hold;
        a value that does not exist is judged the same way."""
        named = list(target.get("form", {}).get("filters", ()))
        if "value" in target:
            named.append({"column": target["entry"], "value": target["value"]})
        return not self._few({"filters": named}, said, principal_id)

    def _few(self, form: Mapping[str, Any], typed: str, principal_id: str) -> bool:
        """A value of the reading that the person did not type in full and that too few people hold."""
        return any(not f.get("kind") and not language.phrase_spans(typed, [f["value"]])
                   and self.engine.few_persons(f["column"], f["value"], principal_id) for f in form["filters"])

    def _spelled(self, question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
                 values: Sequence[tuple[str, str]]) -> dict[str, str]:
        left = read_words.unknown(question, entries, [v for _, v in values], words)
        if not left:
            return {}
        return read_words.spelled(question, left, entries, words,
                                  (*self._set("ask_back_never_correct_words"), *self._set("condition_words")),
                                  float(self._set("ask_back_similarity")), int(self._set("read_words_spelling_letters")))

    def _read_words(self, question: str, principal_id: str, catalogue: Any, entries: Sequence[Mapping[str, Any]],
                    words: Mapping[str, Any], values: Sequence[tuple[str, str]], planner: Any
                    ) -> tuple[list[dict[str, str]], list[str], list[str]] | None:
        """The unknown words, each read by the model against this person's visible entries. None: nothing to read, too many,
        a word the model is never asked about, or no usable answer - the other readers then stand as before."""
        e = self.engine
        left = read_words.unknown(question, entries, [v for _, v in values], words)
        if not left or len(left) > int(self._set("read_words_most")):
            return None
        never = (*self._set("ask_back_never_correct_words"), *self._set("condition_words"))
        if any(read_words.guarded(w, question, never) for w in left):
            return None
        if word_reason(question, entries, catalogue.entries, [v for _, v in values], words, False)[0] == "protected":
            return None
        seen = self._as_read(self._for_model(entries), planner)
        began = time.monotonic()
        answers = read_words.read(question, left, seen, planner, principal_id,
                                  e._service.load_prompt("read_words_prompt"), int(self._set("read_words_asks")),  # noqa: SLF001
                                  float(self._set("read_words_seconds")), int(self._set("read_words_tokens")))
        _LOG.warning("READ-WORDS words=%d seconds=%.1f answered=%s", len(left), time.monotonic() - began, answers is not None)
        return None if answers is None else read_words.readings(answers)

    def _is_fragment(self, question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
                     values: Sequence[tuple[str, str]]) -> bool:
        return followup.fragment(question, entries, values, words, self._set("followup"))

    def model_leads(self, ai: Any) -> bool:
        """The chosen local model is the plan maker: switched on, ready, and the catalogue of a Build is there."""
        if self._set("question_plan_ai") != "plan" or not hasattr(ai, "plan_form") or not ai.enabled() \
                or ai.ready_adapter() is None:
            return False
        try:
            return bool(self.engine.catalogue_now().entries)
        finally:
            self.engine._tls.catalogue = None  # noqa: SLF001

    def _for_model(self, entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """This person's entries as the model may see them: no hidden name."""
        hidden = self.engine._hidden()  # noqa: SLF001
        seen = [x for x in entries if not km.find_restricted(f"{x['id']} {x['name']} {x['meaning']}", hidden)]
        return [{**x, "names": [n for n in x.get("names", ()) if not km.find_restricted(n[0], hidden)]} for x in seen]

    def _stable(self) -> bool:
        return str(self._set("read_stable_beginning")) == "on"

    def _system(self, prompt: str, listed: str, shown: Sequence[Mapping[str, Any]]) -> str:
        """The system text of a whole-sentence reading. Stable beginning on: the list and its examples first, the same for
        the direct reading and the rewrite, so the model server reads them once; then what is asked of it."""
        parts = (listed, plan_list.examples(shown), prompt) if self._stable() else (prompt, listed, plan_list.examples(shown))
        return "\n".join(part for part in parts if part)

    def _direct_prompt(self) -> str:
        """What the model is asked to do with a whole sentence; with the stable beginning also to write it short."""
        load = self.engine._service.load_prompt  # noqa: SLF001
        parts = [load("read_whole_prompt")]
        if self._stable():
            parts.append(load("read_compact_prompt"))
        return "\n".join(part.strip() for part in parts) if len(parts) > 1 else parts[0]

    def _whole_list(self, seen: Sequence[Mapping[str, Any]], planner: Any,
                    whole_sentence: bool) -> tuple[str, tuple[str, list[Any]]] | None:
        """(the system text of a plan, the list in it) when the whole list fits, so that it is the same for every question."""
        load = self.engine._service.load_prompt  # noqa: SLF001
        prompt = self._direct_prompt() if whole_sentence else load("question_plan_prompt")
        fitted = plan_list.fit(
            "", seen, planner.count_tokens,
            int(self._set("whole_sentence_list_tokens" if whole_sentence else "question_plan_list_tokens")),
            prompt="\n".join((prompt, load("read_rewrite_prompt"))) if whole_sentence else "",
            include_examples=whole_sentence)
        if fitted is None or {x["id"] for x in fitted[1]} != {x["id"] for x in qp.listed(seen)}:
            return None
        return (self._system(prompt, *fitted) if whole_sentence else prompt + "\n" + fitted[0]), fitted

    def _as_read(self, seen: list[dict[str, Any]], planner: Any) -> list[dict[str, Any]]:
        """A list that only got new words or meanings is used when the model has read it; until then the one before it, with
        its own names and meanings. Anything taken away or protected counts at once."""
        has_read = getattr(planner, "has_read", None)
        if has_read is None or not self._stable() or all(map(has_read, self._texts(seen, planner))):
            return seen
        for old in reversed(self._kept):
            if only_adds(old, seen) and self._for_model(old) == old:  # also checked against today's hidden names
                texts = self._texts(old, planner)
                if texts and has_read(texts[0]):
                    words = {x["id"]: {k: x[k] for k in ("meaning", "row", "names") if k in x} for x in old}
                    return [{**x, **words[x["id"]]} for x in seen]  # what this question added to the entries stays
        return seen

    def ready(self, principal_id: str, planner: Any) -> bool:
        """False: the model has not read this person's list yet (first start, after a Build), so a question would have to
        wait for that. True also where nothing is read in advance."""
        reads_ahead = getattr(planner, "reads_ahead", None)
        if reads_ahead is None or not reads_ahead() or not self._stable():
            return True
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        try:
            catalogue = e.catalogue_now()
            e._tls.catalogue, e._tls.ask_members = catalogue, None  # noqa: SLF001
            seen = self._for_model(self._listing(catalogue, principal_id))
        finally:
            e._tls.catalogue = None  # noqa: SLF001
        used = self._as_read(seen, planner)
        texts = self._texts(used, planner)
        if not texts:  # a list chosen per question is never read ahead
            return True
        if all(map(planner.has_read, texts if used is seen else texts[:1])):  # the list before: its planning list
            return True
        self.waiting = (self.waiting[0] + 1, principal_id)  # the advance reading takes this person's list next
        return False

    def beginnings(self, principal_id: str, planner: Any) -> list[str]:
        """The system texts this person's next questions will start with, when they do not depend on the question (the whole
        list fits). Made only from this person's own entries. Switch off: none, nothing is read in advance."""
        e = self.engine
        if not self._stable():
            return []
        confirm = getattr(e, "_confirm_way", None)
        if confirm is not None and confirm.on():  # its questions start with its own text
            return confirm.beginnings(principal_id, planner)
        e._tls.catalogue = None  # noqa: SLF001
        try:
            catalogue = e.catalogue_now()
            if not catalogue.entries:
                return []
            e._tls.catalogue = catalogue  # noqa: SLF001
            e._tls.ask_members = None  # noqa: SLF001
            seen = self._for_model(self._listing(catalogue, principal_id))
        finally:
            e._tls.catalogue = None  # noqa: SLF001
        texts = self._texts(seen, planner)
        if texts and seen not in self._kept:
            self._kept = [*self._kept, seen][-2 * int(self._set("stable_beginning_people")):]
        return texts

    def _texts(self, seen: list[dict[str, Any]], planner: Any) -> list[str]:
        whole = {x["id"] for x in qp.listed(seen)}
        if not whole:
            return []
        if self.engine._dialog_way.on():  # noqa: SLF001 - dialog31: that way's own beginning, one per set of rights
            return self.engine._dialog_way.texts(seen, planner)  # noqa: SLF001
        load = self.engine._service.load_prompt  # noqa: SLF001
        whole_sentence = str(self._set("read_whole_sentence")) == "on"
        out: list[str] = []
        fitted = self._whole_list(seen, planner, whole_sentence)
        if fitted is not None:  # a list chosen per question is never read ahead
            system, fitted = fitted
            out.append(system)  # the large planning list is read first
            if whole_sentence:  # the rewrite starts with the same list and is kept in a slot of its own
                out.append(self._system(load("read_rewrite_prompt"), *fitted))
        if whole_sentence:  # a question code reads exactly still gets the model's plan of way 1: its list is read too
            plain = load("question_plan_prompt")
            fitted = plan_list.fit("", seen, planner.count_tokens, int(self._set("question_plan_list_tokens")))
            if fitted is not None and {x["id"] for x in fitted[1]} == whole:
                out.append(plain + "\n" + fitted[0])
        if not whole_sentence and str(self._set("read_words")) == "on":  # the word step reads its list in both orders
            out += read_words.systems(seen, load("read_words_prompt"), int(self._set("read_words_asks")))
        return out

    def _model_plan(self, question: str, principal_id: str, entries: Sequence[Mapping[str, Any]],
                    words: Mapping[str, Any], planner: Any, again: bool,
                    values: Sequence[tuple[str, str]] = (), *, deadline: float | None = None,
                    seconds_cap: float | None = None, tokens_cap: int | None = None) -> ModelRead:
        """The model's reading, checked. It gets this person's part of the layer, the part that fits the question first, and a
        form that can not take a wrong column or split. Thinking `automatic`: never on the first reading."""
        e = self.engine
        seen = self._for_model(entries)
        if not qp.listed(seen):
            return ModelRead()
        began = time.monotonic()
        whole_sentence = deadline is not None
        seen = self._as_read(seen, planner)
        prompt = (self._direct_prompt() if whole_sentence
                  else e._service.load_prompt("question_plan_prompt"))  # noqa: SLF001
        list_limit = self._set("whole_sentence_list_tokens") if whole_sentence else self._set("question_plan_list_tokens")
        budget_prompt = ("\n".join((prompt, e._service.load_prompt("read_rewrite_prompt")))
                         if whole_sentence else "")  # noqa: SLF001
        event_required = tuple(_event_keys(question, seen, words))
        fitted = plan_list.fit(question, seen, planner.count_tokens, int(list_limit), values=values if whole_sentence else (),
                               required=event_required, prompt=budget_prompt, include_examples=whole_sentence)
        _LOG.warning("PLAN-MODEL time list_seconds=%.2f", time.monotonic() - began)
        if fitted is None:
            return ModelRead(too_big=True)
        listed, shown = fitted
        mode = self._mode()
        # never thinking on the first reading (it rarely answered in time): only after "None of these"
        tries = (False,) if deadline is not None else {"always": (True,), "off": (False,)}.get(
            mode, (True,) if again else (False,))
        system = self._system(prompt, listed, shown) if whole_sentence else prompt + "\n" + listed
        schema = plan_list.schema(seen, shown, self._set("question_plan_limits"), whole_sentence=whole_sentence)
        left: tuple[str, ...] = ()
        for think in tries:
            tokens = int(self._set("question_plan_ai_tokens")) + (int(self._set("question_plan_think_tokens")) if think else 0)
            if tokens_cap is not None:
                tokens = min(tokens, tokens_cap)
            seconds = float(self._ai("plan_think_wait_seconds", "question_plan_think_seconds") if think
                            else self._ai("plan_wait_seconds", "question_plan_ai_seconds"))
            if seconds_cap is not None:
                seconds = min(seconds, seconds_cap)
            if deadline is not None:
                seconds = min(seconds, deadline - time.monotonic())
            if seconds <= 0:
                break
            began = time.monotonic()
            form = planner.plan_form(question, principal_id, system_prompt=system, schema=schema, think=think,
                                     seconds=seconds, max_tokens=tokens)
            explained = bound = None
            if form is not None:
                form = plan_rules.completed(question, plan_list.filled(form), seen, words)
                bound = plan_list.bound(question, form, seen, whole=whole_sentence)
                if whole_sentence and plan_rules.validate_reading(question, form, seen, values, words):
                    explained = None
                else:
                    explained = accepted(question, form, shown, words, bound.words)
                if explained is None and form.get("column") != cg.NONE:
                    declared = plan_rules.unaccounted_words(question, form, shown, words)
                    left = tuple(dict.fromkeys((*uncovered_words(question, form, shown, words, bound.words), *declared)))
            _LOG.warning("PLAN-MODEL think=%s seconds=%.1f result=%s", think, time.monotonic() - began,  # no words, no names
                         "none" if form is None else "rejected" if explained is None else "reading")
            if form is None:
                break  # late or broken: a second wait would only be longer
            if explained is not None:
                return ModelRead(dict(form), explained, bound.ask, bound.also,
                                 listing=listed, shown=tuple(shown))
        return ModelRead(left=left, listing=listed, shown=tuple(shown))

    def _rewrite_candidates(self, question: str, principal_id: str, words: Mapping[str, Any],
                            values: Sequence[tuple[str, str]], planner: Any, direct: ModelRead,
                            deadline: float) -> list[dict[str, Any]] | None:
        """Read the rewrite and validate every derived candidate against the original question."""
        if not direct.listing or not direct.shown:
            return None
        seconds = min(float(self._set("whole_sentence_call_seconds")), deadline - time.monotonic())
        if seconds <= 0:
            return None
        prompt = self.engine._service.load_prompt("read_rewrite_prompt")  # noqa: SLF001
        system = self._system(prompt, direct.listing, direct.shown)
        schema = {"type": "object", "properties": {"question": {"type": "string",
                  "maxLength": int(self._set("whole_sentence_rewrite_chars"))}},
                  "required": ["question"], "additionalProperties": False}
        reply = planner.plan_form(question, principal_id, system_prompt=system, schema=schema,
                                  think=False, seconds=seconds,
                                  max_tokens=int(self._set("whole_sentence_rewrite_tokens")))
        raw = (reply or {}).get("question") if isinstance(reply, Mapping) else None
        protected = [value for _, value in values]
        protected.extend(get_engine_setting("answer", "condition_words"))
        protected.extend(self._set("ask_back_never_correct_words"))
        protected.extend(words.get("deduction_words", ()))
        protected.extend(language.load().months)
        for group in words["numbers"].values():
            protected.extend(group)
        rewritten = read_words.rewritten(question, raw, tuple(dict.fromkeys(protected)))
        if rewritten is None:
            return None
        forms: list[dict[str, Any]] = []
        for candidate, _ in candidates(rewritten, direct.shown, values, words):
            form = plan_rules.completed(question, plan_list.filled(candidate), direct.shown, words)
            bindings = plan_list.bound(question, form, direct.shown, whole=True)
            if plan_rules.validate_reading(question, form, direct.shown, values, words):
                continue
            if any(not read_words.uses(form, {phrase: identifier}) for phrase, identifier in direct.ask):
                continue
            explained = (*bindings.words, *(phrase for phrase, _ in direct.ask))
            if accepted(question, form, direct.shown, words, explained) is None:
                continue
            forms.append(dict(form))
        return forms

    def offer(self, question: str, principal_id: str, conversation_id: str, after: str = "", *, again: bool = False,
              without: Sequence[str] = ()) -> Any:
        """The code way first: what it offers is the answer and the AI is not asked. Else the AI reads the question; its
        refusal never stands in place of what the code way said. So a question is never worse off with the AI on."""
        e = self.engine
        planner = getattr(e._tls, "planner", None)  # noqa: SLF001
        e._tls.planner = None  # noqa: SLF001
        try:
            code = self._offer_values(question, principal_id, conversation_id, after, again=again, without=without)
        finally:
            e._tls.planner = planner  # noqa: SLF001
        if planner is None or code is not None and code.choices:
            return code
        key = (principal_id, conversation_id)
        kept = self._refused.get(key)  # what a sentence continuing this one is told
        read = self._offer(question, principal_id, conversation_id, after, again=again, without=without)
        if code is None or read is not None and read.choices:
            return read
        self._pending.pop(key, None)
        if kept is None:
            self._refused.pop(key, None)
        else:
            self._refused[key] = kept
        return code

    def _offer_values(self, question: str, principal_id: str, conversation_id: str, after: str, *, again: bool,
                      without: Sequence[str]) -> Any:
        """`_offer`; where two stored values fit what was said, the readings of both stand on one card."""
        key = (principal_id, conversation_id)
        self.engine._tls.fits, self.engine._tls.parts = [], []  # noqa: SLF001
        first = self._offer(question, principal_id, conversation_id, after, again=again, without=without)
        fits = self.engine._tls.fits  # noqa: SLF001
        parts = list(dict.fromkeys(self.engine._tls.parts))  # noqa: SLF001
        if len(fits) < 2:
            if parts and first is not None and first.choices and key in self._pending:
                return self._beside_parts(first, question, principal_id, conversation_id, after, parts, again=again,
                                          without=without)
            return first
        cards = []
        for value in fits:
            if cards:
                self._offer(question, principal_id, conversation_id, after, again=again, without=without, taken=value)
            pending = self._pending.pop(key, None)
            if pending is not None and pending.shown:
                cards.append((pending, self.engine._tls.card))  # noqa: SLF001
        if len(cards) < 2:  # only one of the two reads: it is not the only one that was said, so neither is offered
            return None
        most = int(self._set("question_plan_choices"))
        shown: dict[str, tuple[dict[str, Any], str]] = {}
        for place in range(most):  # in turn, so that each value has its button
            for pending, _ in cards:
                items = list(pending.shown.items())
                if place < len(items) and len(shown) < max(most, len(cards)):
                    shown[items[place][0]] = items[place][1]
        merged = replace(cards[0][0], shown=shown,
                         learnt={k: v for pending, _ in cards for k, v in pending.learnt.items()})
        resources = [r for _, card in cards for r in card.resources]
        entries = self._listing(self.engine.catalogue_now(), principal_id)
        first = self._card(key, merged, entries, [s for _, s in shown.values()], resources)
        if parts and first is not None and first.choices and key in self._pending:
            return self._beside_parts(first, question, principal_id, conversation_id, after, parts, again=again,
                                      without=without)
        return first

    def _beside_parts(self, narrowed: Any, question: str, principal_id: str, conversation_id: str, after: str,
                      parts: Sequence[tuple[str, tuple[str, ...]]], *, again: bool, without: Sequence[str]) -> Any:
        """Offer the reading without each part-of-value match beside any supported narrowing."""
        from autorag.engine.answer_engine import Answer

        e, key = self.engine, (principal_id, conversation_id)
        held = self._pending.pop(key)
        cut = question
        values = {value for _, fits in parts for value in fits}
        for word, _ in parts:
            cut = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", " ", cut, flags=re.IGNORECASE)
        cut = re.sub(r"\s+(?=[?.!,]|$)", "", re.sub(r"\s{2,}", " ", cut)).strip()
        said = e._clean(", ".join(dict.fromkeys(word for word, _ in parts)))  # noqa: SLF001
        most = int(self._set("question_plan_choices"))
        entries = self._listing(e.catalogue_now(), principal_id)
        plain: dict[str, tuple[dict[str, Any], str]] = {}
        kept = []
        for value, pair in held.shown.items():
            form, sentence = pair
            filters = [item for item in form["filters"] if item["value"] not in values]
            unfiltered = period_without_removed_value({**form, "filters": filters}, cut, e._wall().date())  # noqa: SLF001
            if filters != form["filters"] or unfiltered.get("year") != form.get("year", 0) \
                    or unfiltered.get("month") != form.get("month", 0):
                if self._computes(unfiltered, principal_id) is None:
                    key_text = qp.plan_words(unfiltered, entries)
                    plain.setdefault(key_text, (unfiltered, qp.sentence(unfiltered, entries)))
            if any(item["value"] in values for item in form["filters"]) \
                    and self._computes(form, principal_id, require_rows=True) is None:
                kept.append((value, pair))
        shown = dict([*plain.items(), *kept][:most])
        if not shown:
            self._refused.pop(key, None)
            return e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-WORD-LEFT",
                                    message=get_message("PLAN-SAY-WORD-LEFT", words=said)))
        note = get_message("PLAN-SAY-NOT-USED", words=said)
        pending = replace(held, shown=shown, notes={
            value: note for value, (form, _) in shown.items()
            if not any(item["value"] in values for item in form["filters"])
        })
        resources = [*narrowed.resources]
        sentences = [f"{sentence} {pending.notes.get(value, '')}".strip()
                     for value, (_, sentence) in shown.items()]
        return self._card(key, pending, entries, sentences, resources)

    def _offer(self, question: str, principal_id: str, conversation_id: str, after: str, *, again: bool,
               without: Sequence[str], taken: str = "") -> Any:
        """The reply that offers readings of the question; else the true reason why there is none; None: nothing better than
        `after` (the message the word reader gave) can be said."""
        from autorag.engine.answer_engine import Answer

        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        if not catalogue.entries:
            return None
        e._tls.catalogue = catalogue  # noqa: SLF001 - the member list is read for this catalogue
        e._tls.ask_members = None  # noqa: SLF001
        access, mark = e._ask_back._access(principal_id), _mark(catalogue)  # noqa: SLF001
        if language.unused_words(question, meant=()).two:  # one question at a time
            return e._worded(Answer(ar.REFUSAL, message_id="MSG-SEM-115", message=get_message("MSG-SEM-115")))  # noqa: SLF001
        entries = self._listing(catalogue, principal_id)
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        typed, question = question, dated(question, e._wall().date(), first=True)  # noqa: SLF001
        question, saved, required = self._saved_words(question, principal_id, catalogue, entries)
        values = self._values(catalogue, entries, question, principal_id)
        reads = str(self._set("read_words")) == "on"
        whole_sentence = str(self._set("read_whole_sentence")) == "on"
        spelling = self._spelled(question, entries, words, values) if reads else {}
        kept_words = {w for reading in saved for phrase in reading for w in phrase.split()}  # a saved word is no mistake
        spelling = {typed: right for typed, right in spelling.items() if typed.casefold() not in kept_words}
        things = [set(plan_list.stems(" ".join((x["name"], *gm.words_of(x["table"]))))) for x in entries if x["kind"] == gm.TABLE]
        said_things = set(plan_list.stems(question))
        if any(mine & said_things for mine in things):  # one thing is named: an unknown word is never made a second one
            spelling = {typed: right for typed, right in spelling.items()
                        if not any(set(plan_list.stems(right)) & mine for mine in things)}
        if spelling:  # letters repaired for the reading; the person reads each repair before the click
            question = read_words.replaced(question, spelling)
            values = self._values(catalogue, entries, question, principal_id)
        if reads:  # a stored value said loosely: read as the stored one, shown in full on the button
            question, values = self._loose(question, principal_id, catalogue, entries, words, values, spelling, taken)
            if values is None:
                return None
        said_values = " ".join(value for _, value in values).casefold()
        if [w for w in _personal(question, entries, words, wording.words(e._service)) if w not in said_values] or _cannot(question, words) \
                or rb.cannot(question) or plan_rules.undefined(question, entries, [v for _, v in values]):
            return self._reason(question, principal_id, entries, words, [], [], values, after, catalogue=catalogue)  # no button
        if self._is_fragment(typed, entries, words, values):  # nothing to continue: never read as something else
            return None
        shown: dict[str, tuple[dict[str, Any], str]] = {}
        learnt: dict[str, dict[str, str]] = {}
        resources: list[str] = []
        sentences: list[str] = []
        known = {x["id"]: x for x in entries}
        most = int(self._set("question_plan_choices"))
        why: list[tuple[str, dict[str, str]]] = []
        hidden = e._hidden()  # noqa: SLF001
        core_said: list[tuple[str, dict[str, str]]] = []  # what the core says about the best reading it refuses
        named_by_column = self._named_by_column(catalogue, entries, question, principal_id, words)
        plans = candidates(question, entries, values, words, why, named_by_column=named_by_column)
        # the question names a figure this person may not see ("total units"): no other figure is offered in its place
        best = candidates(question, self._everything(catalogue), values, words)
        if best and best[0][0]["column"] not in {x["id"] for x in entries}:
            plans = []  # from here on it is answered like a name that does not exist
        everything = self._everything(catalogue)
        rule = plan_rules.no_substitute(question, everything, entries, words)  # no other figure takes a blocked one's place
        planner = getattr(e._tls, "planner", None)  # noqa: SLF001
        held = bool(best) and best[0][0]["column"] not in {x["id"] for x in entries}
        # a word nothing here stands for is never guessed at by a model: a guess drops it or swaps it for another thing
        foreign = read_words.unknown(question, entries, [value for _, value in values], words)
        free = planner is not None and not [w for w in why if w[0] != "PLAN-SAY-PER-WHOLE"] and not held \
            and not rb.price_asked(question) and not foreign and not saved and not required \
            and not named_by_column  # a saved word needs no model; a condition named by its column is read by code only
        meant: tuple[list[dict[str, str]], list[str], list[str]] | None = None  # readings, conditions, words for nothing
        if reads and free and not whole_sentence and (rule is None or rule.allowed):
            meant = self._read_words(question, principal_id, catalogue, entries, words, values, planner)
        if meant is not None and meant[1]:  # a condition is never dropped: asked about, or refused with the word
            said = get_message("PLAN-SAY-NO-DEFINITION", words=e._clean(", ".join(meant[1])))  # noqa: SLF001
            self._pending.pop((principal_id, conversation_id), None)
            return e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-NO-DEFINITION", message=said))  # noqa: SLF001
        read_as: dict[int, dict[str, str]] = {}  # per plan: the words bound to entries
        differing_readers = False
        if meant is not None:  # the word step stands for the model's plan: the AI never writes a plan here
            modelled = ModelRead(left=tuple(meant[2]))
            found = []
            for reading in meant[0]:
                mine = [(form, tuple(x for x in explained if x not in reading))
                        for form, explained in candidates(question, read_words.bound(entries, reading), values, words, why,
                                                          read=tuple(reading))
                        if read_words.uses(form, reading)]
                read_as.update({id(form): reading for form, _ in mine})
                found.append(mine)
            plans = [p for row in itertools.zip_longest(*found) for p in row if p is not None]
        elif whole_sentence and free and not (len(plans) == 1 and not qp.unused(question, plans[0][0], entries, words)):
            deadline = time.monotonic() + float(self._set("whole_sentence_deadline_seconds"))
            direct = self._model_plan(
                question, principal_id, entries, words, planner, False, values, deadline=deadline,
                seconds_cap=float(self._set("whole_sentence_call_seconds")),
                tokens_cap=int(self._set("whole_sentence_direct_tokens")))
            exact_unknown = read_words.unknown(question, entries, [value for _, value in values], words)
            run_rewrite = str(self._set("second_reading")) == "always" or bool(exact_unknown)
            rewrites = self._rewrite_candidates(question, principal_id, words, values, planner, direct, deadline) \
                if run_rewrite else None
            if rewrites:
                rewrites = [form for index, form in enumerate(rewrites)
                            if not any(plan_rules.same_to_read(form, earlier, entries)
                                       for earlier in rewrites[:index])]
            agreed = bool(direct.form and rewrites is not None and len(rewrites) == 1
                          and plan_rules.same_to_read(direct.form, rewrites[0], direct.shown))
            single_card = str(self._set("one_reader")) == "card" and direct.form is not None \
                and (rewrites is None or not rewrites)
            if not agreed and not single_card and direct.form and rewrites and str(self._set("readers_differ")) == "choices":
                plans = [(direct.form, direct.explained), *((form, ()) for form in rewrites)]
                modelled = direct
                differing_readers = True
            elif not agreed and not single_card and direct.form:
                if direct.form and rewrites:
                    message_id = "PLAN-SAY-READER-DIFFERENCE"
                    message = get_message(message_id, first=qp.sentence(direct.form, entries),
                                          second=qp.sentence(rewrites[0], entries))
                elif direct.left:
                    message_id = "PLAN-SAY-UNACCOUNTED-WORD"
                    message = get_message(message_id, word=direct.left[0])
                else:
                    message_id = "PLAN-SAY-READER-UNCLEAR"
                    message = get_message(message_id)
                self._pending.pop((principal_id, conversation_id), None)
                return e._hidden_now_pass(e._worded(Answer(
                    ar.REFUSAL, message_id=message_id, message=message)))  # noqa: SLF001
            if direct.form is not None and (agreed or single_card):
                plans = [(direct.form, direct.explained)]
            modelled = direct
        else:
            modelled = self._model_plan(question, principal_id, entries, words, planner, again, values) if free else ModelRead()
        if saved or required:  # the person's words: read by code with them, always a card
            mine = []
            for reading in saved or [{}]:
                for form, explained in candidates(question, read_words.bound(entries, reading), values, words, why,
                                                  read=tuple(reading)):
                    held_to = {(f["column"], f["value"].casefold()) for f in form["filters"]}
                    if read_words.uses(form, reading) and {(c, v.casefold()) for c, v in required} <= held_to:
                        read_as[id(form)] = reading
                        mine.append((form, tuple(x for x in explained if x not in reading)))
            plans = mine or ([] if required else plans)
        # two steps code can not write alone go to the model; its reason stands only when nothing is offered
        only_model: tuple[tuple[str, str], ...] = ()
        if modelled.form is not None and not modelled.ask:  # a word only the model ties to an entry is a guess
            only_model = modelled.ask
            read = [(modelled.form, modelled.explained), *_as_well(modelled.form, modelled.also, entries)]
            plans = plan_rules.ordered(plans, read)
        plans = fit(question, plans, entries, words)
        selected_plans = plans if differing_readers else plans[: most * most]
        asked_group = rb.head(question, entries, values, words)
        calculated: list[tuple[Any, ...]] = []
        which: list[str] = []  # a value of several places: what the question back says besides the buttons
        for place, (first, explained) in enumerate(selected_plans):
            if asked_group is not None and first["split"] and not set(first["split"]) <= asked_group[1]:
                why.append(("PLAN-SAY-NO-HEAD", {"word": asked_group[0]}))  # grouped by what is said first, or not at all
                continue
            same = (first["operation"], first["column"], tuple(first["split"]), first["year"], first["month"], first["top"],
                    first.get("per", ""), tuple((f["column"], f["value"]) for f in first["filters"]))
            if same in calculated:  # two buttons never calculate one thing
                continue
            calculated.append(same)
            entry = known.get(first["column"])
            if entry is not None and rb.one_record_for_a_total(question, first, entry, words):
                continue
            of_rows = plan_rules.row_value(question, first, everything, words)
            if of_rows is not None:  # the value of a row or order: the calculation that stands for it, else no number
                word, products = of_rows
                product = next((known[p] for p in products if p in known), None)
                if product is None or first["operation"] not in (*product["operations"], *product["waiting"]):
                    why.append(("PLAN-SAY-WORD-LEFT", {"words": word}))
                    continue
                if first["operation"] not in product["operations"]:  # waits for the admin's Yes
                    why.append(("PLAN-SAY-NOT-CONFIRMED", {"word": word.capitalize()}))
                    continue
                first = {**first, "column": product["id"]}
            # a count with two meanings is offered as both of them or not at all
            if rule is not None and first["column"] not in rule.allowed:
                continue
            if plan_rules.misplaced(question, first, entries, values):  # the question names another column
                continue
            twice = plan_rules.word_used_twice(question, first, entries)  # one word, value and date: both are asked
            readings = twice or plan_rules.pieces(question, first, entries, words)
            if len(readings) > 1 and any(plan_rules.counts_already(f, readings[0]["of"], entries) for f, _ in shown.values()):
                readings = [first]  # the thing is offered already, counted from its own table: no second pair beside it
            spread, spread_notes = self._placed(catalogue, first, values, known, principal_id, question=question)
            several = len(spread) > 1
            if several:  # only the places are asked now: one complete reading for each, nearest first
                if len(readings) > 1:
                    why.append(("PLAN-SAY-WHICH-PLACE", {"value": ", ".join(f["value"] for f in first["filters"])}))
                    break
                shown.clear()
                sentences.clear()
                resources.clear()
                readings = spread
            elif not differing_readers and len(shown) + len(readings) > most:
                if shown:
                    break
            ready: list[tuple[str, dict[str, Any], str, list[str]]] = []
            for form in readings:
                if several and len(ready) >= most:  # more places than buttons: said, never cut silently
                    which.append(get_message("PLAN-SAY-MORE-PLACES"))
                    break
                if whole_sentence and plan_rules.validate_reading(question, form, entries, values, words):
                    why.append((ASK, {}))
                    break
                dropped = plan_rules.unexplained_verbs(question, form, entries)  # both ways, also after "None of these"
                if dropped:
                    why.append(("PLAN-SAY-WORD-LEFT", {"words": ", ".join(dropped)}))
                    break
                if several:
                    not_looked = [n for n in spread_notes if n[0] != "PLAN-SAY-VALUE-ALSO"]
                else:
                    placed, not_looked = self._placed(catalogue, form, values, known, principal_id, question=question)
                    if len(placed) != 1:
                        why.extend(not_looked)
                        break
                try:
                    plan = cg.read_plan(form)
                    prepared = cg.prepare(catalogue, plan, operation_words=plan.operation)
                except cg.Refused as refused:
                    if place == 0 and refused.fields.get("reason") == cg.CONFIRM:
                        core_said.append((refused.message_id, {**refused.fields, "reason": get_message(cg.CONFIRM)}))
                    if several:
                        which.extend(self._cannot_filter(first, form, known))
                        continue
                    break
                table = known[form["column"]]["table"]
                dates = [e["name"] for e in entries if e["table"] == table and e["role"] == gm.R_DATE]
                if form["year"] and not form.get("date") and not known[form["column"]]["date"] and len(dates) > 1:  # none is the usual one: ask
                    why.append(("PLAN-SAY-WHICH-DATE", {"dates": ", ".join(dates)}))
                    break
                columns = [(table, column) for table, column in prepared.columns]
                e._tls.trial_resources = []  # noqa: SLF001
                sentence = qp.sentence(form, entries)
                value = qp.plan_words(form, entries)
                thing = detail_rows(question, form, entries, words)
                if thing:  # only detail rows fit: the difference is said first
                    sentence = get_message("PLAN-SAY-DETAIL-ROWS", thing=thing, sentence=sentence)
                refusal = self._computes(form, principal_id)
                if refusal is not None:
                    if place == 0 and refusal.message_id in set(self._set("question_plan_core_reasons")):
                        core_said.append((refusal.message_id, {"": refusal.message}))
                    if several:  # the place stands all the same: said, not left out
                        which.extend(self._cannot_filter(first, form, known))
                        continue
                    break  # a reading the core would refuse is no button
                explained = tuple(x for x in explained if x not in spelling.values())
                if explained:
                    sentence += qp.took(", ".join(explained), qp.said_name(form["column"], entries))
                    value = f"{value} ({', '.join(explained)})"
                if first is modelled.form:  # words only the model ties to an entry are said as that
                    for said_as, identifier in only_model:
                        sentence += qp.took(said_as, qp.said_name(identifier, entries))
                for word, identifier in read_as.get(id(first), {}).items():
                    sentence += qp.took(word, qp.said_name(identifier, entries))
                    value = f"{value} ({word}: {known[identifier]['name']})"
                for word, right in spelling.items():
                    sentence += qp.took(word, right)
                for message_id, fields in not_looked:
                    sentence += " " + get_message(message_id, **{k: e._clean(v) for k, v in fields.items()})  # noqa: SLF001
                if value in shown or value in without or km.find_restricted(f"{value} {sentence}", hidden) \
                        or self._few(form, typed, principal_id) \
                        or e._click_refuses(value, principal_id):  # noqa: SLF001 - never a button that answers "protected"
                    if several:
                        continue
                    break
                learnt[value] = {**{w: i for w, i in only_model if first is modelled.form}, **read_as.get(id(first), {}),
                                 **{w: form["column"] for w in explained}}
                ready.append((value, form, sentence, self._used(catalogue, columns, known[form["column"]])))
            if not several and len(ready) != len(readings) and not (twice and ready):
                continue
            if several and ready:
                said = ", ".join(dict.fromkeys(f["value"] for f in first["filters"]))
                which.insert(0, get_message("PLAN-SAY-WHICH-PLACE", value=e._clean(said)))  # noqa: SLF001
                which += [get_message(i, **{k: e._clean(v) for k, v in fields.items()})  # noqa: SLF001
                          for i, fields in spread_notes if i == "PLAN-SAY-VALUE-ALSO"]
            for value, form, sentence, used in ready:
                shown[value] = (form, sentence)
                sentences.append(sentence)
                resources += used
            if several and ready or len(shown) >= most and not differing_readers:
                break
        key = (principal_id, conversation_id)
        self._pending.pop(key, None)
        self._refused.pop(key, None)
        if not shown:
            out = self._reason(question, principal_id, entries, words, why, core_said, values, after, modelled,
                               catalogue=catalogue, rule=rule)
            if out is not None:
                self._refused[key] = (out, access, mark)
                while len(self._refused) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
                    self._refused.popitem(last=False)
            return out
        if access != e._ask_back._access(principal_id) or (  # noqa: SLF001 - rights moved while the readings were made
                resources and not e._gate.check(principal_id, tuple(dict.fromkeys(resources))).allowed):  # noqa: SLF001
            return None
        thought = again or (planner is not None and self._mode() == "always")
        return self._card(key, _Pending(shown, typed, access, mark, thought, learnt=learnt), entries, sentences, resources,
                          which, differing_readers, question)

    def _card(self, key: tuple[str, str], pending: _Pending, entries: Sequence[Mapping[str, Any]], sentences: Sequence[str],
              resources: Sequence[str], which: Sequence[str] = (), differing_readers: bool = False, question: str = "") -> Any:
        """The question for the click: the readings as buttons, and "None of these"."""
        from autorag.engine.answer_engine import Answer

        e, shown = self.engine, pending.shown
        question, words = question or pending.question, qp.words_of_the_app(e._service)  # noqa: SLF001
        self._pending[key] = pending
        while len(self._pending) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._pending.popitem(last=False)
        none = get_message("PLAN-SAY-NONE")
        labels, common = qp.buttons({v: form for v, (form, _) in shown.items()}, entries)
        labels = [get_message("PLAN-SAY-DETAIL-ROWS", thing=thing, sentence=label) if thing else label
                  for label, thing in zip(labels, (detail_rows(question, f, entries, words) for f, _ in shown.values()))]
        labels = [f"{label} {pending.notes[value]}" if value in pending.notes else label
                  for label, value in zip(labels, shown)]
        buttons = tuple(map(ask_back.Choice, labels, shown)) + (ask_back.Choice(none, none),)
        text = (get_message("PLAN-SAY-READER-CHOICES", first=sentences[0], second=sentences[1])
                if differing_readers and len(sentences) > 1 else
                get_message("PLAN-SAY-ONE", sentence=sentences[0]) if len(sentences) == 1 else
                qp.two_lines(get_message(ASK), [common] if common else []))
        if which:
            text = qp.two_lines(" ".join(dict.fromkeys(which)), [common] if common else [])
        e._tls.card = Answer(  # noqa: SLF001
            ar.METRIC, message_id=ASK, message=text, choices=buttons, resources=tuple(dict.fromkeys(resources)))
        return e._hidden_now_pass(e._tls.card)  # noqa: SLF001

    def _used(self, catalogue: Any, columns: Sequence[tuple[str, str]], entry: Mapping[str, Any]) -> list[str]:
        """The resources a reading rests on: its columns, what its trial touched, and its date."""
        used = [p + (f"/{column}" if column else "") for table, column in columns
                for p in mb.table_paths((table,), catalogue.source_id)]
        used += getattr(self.engine._tls, "trial_resources", [])  # noqa: SLF001 - link, count and date columns too
        if entry["date"]:
            used += [f"{p}/{entry['date']}" for p in mb.table_paths((entry["table"],), catalogue.source_id)]
        return used

    def _reason(self, question: str, principal_id: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
                why: Sequence[tuple[str, dict[str, str]]], core_said: Sequence[tuple[str, dict[str, str]]],
                values: Sequence[tuple[str, str]], after: str, modelled: ModelRead = ModelRead(), *, catalogue: Any,
                rule: "plan_rules.NoSubstitute | None" = None) -> Any:
        """The refusal that says why, when no reading can be offered."""
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        said = " ".join(value for _, value in values).casefold()
        # a personal column counts only for a person with the right to it: without, its name is like an invented one
        told = [x for x in catalogue.entries if x.role != gm.R_PERSONAL
                or e._may_see_column(principal_id, x.table, x.column, catalogue.source_id)]  # noqa: SLF001
        kind, stopped = word_reason(question, entries, told, [v for _, v in values], words,
                                    bool(self._set("missing_right_reason")))
        if [w for w in _personal(question, entries, words, wording.words(e._service)) if w not in said]:
            message_id, fields = "PLAN-SAY-PERSONAL", {}
        elif _cannot(question, words) or rb.cannot(question):
            message_id, fields = _cannot(question, words) or rb.cannot(question), {}
        elif asks_closed_names(question, entries, catalogue.entries, words):
            message_id, fields = "PLAN-SAY-PROTECTED", {}
        elif plan_rules.undefined(question, entries, [v for _, v in values]):
            undefined = plan_rules.undefined(question, entries, [v for _, v in values])
            message_id, fields = "PLAN-SAY-NO-DEFINITION", {"words": ", ".join(undefined)}
        elif rule is not None and not rule.allowed and rule.why in ("waits", "not_summable"):
            message_id, fields = _blocked(rule)
        elif why:
            message_id, fields = why[0]
        elif core_said and after in set(self._set("question_plan_reason_after")):
            message_id, fields = core_said[0]
        elif qp._months_named(question) and not re.search(r"(?<!\d)(?:19|20)\d\d(?!\d)", question):  # noqa: SLF001
            month = language.load().months[qp._months_named(question)[0] - 1].capitalize()  # noqa: SLF001
            message_id, fields = "PLAN-SAY-WHICH-YEAR", {"month": month}
        elif modelled.too_big:
            message_id, fields = "PLAN-SAY-TOO-BIG", {}
        elif kind == "protected":
            message_id, fields = "PLAN-SAY-PROTECTED", {}
        elif kind == "unknown" and after in set(self._set("question_plan_nothing_after")):
            message_id, fields = NOTHING_CALLED, {}  # no word said back: a forbidden name reads like an invented one
        elif modelled.left:  # ask back and name the word nothing stands for
            message_id, fields = ("PLAN-SAY-UNACCOUNTED-WORD", {"word": modelled.left[0]}) if self._whole() \
                else ("PLAN-SAY-WORD-LEFT", {"words": ", ".join(modelled.left)})
        elif after in set(self._set("question_plan_no_split_after")):
            message_id, fields = "PLAN-SAY-NO-SPLIT", {}
        else:
            return None
        said = fields.get("") or get_message(message_id, **{k: e._clean(v) for k, v in fields.items()})  # noqa: SLF001
        return e._worded(Answer(ar.REFUSAL, message_id=message_id, message=said))  # noqa: SLF001

    def _cannot_filter(self, first: Mapping[str, Any], form: Mapping[str, Any],
                       known: Mapping[str, Mapping[str, Any]]) -> list[str]:
        """The sentence for a place of the value that no button can filter."""
        e = self.engine
        return [get_message("PLAN-SAY-VALUE-ALSO", value=e._clean(f["value"]),  # noqa: SLF001
                            places=e._clean(self._named(f["column"], known)))  # noqa: SLF001
                for f in form["filters"]]

    def _computes(self, form: Mapping[str, Any], principal_id: str, *, require_rows: bool = False) -> Any:
        """The guarded path up to the query (rights, links, formula), tried with nothing read, shown or recorded. None:
        it computes; else the refusal. `require_rows`: the data is read, unshown, to see that records are behind it."""
        e = self.engine
        mode = "quiet" if require_rows else "trial"  # a trial reads no rows, so it can not tell whether there are any
        setattr(e._tls, mode, True)  # noqa: SLF001
        try:  # a split by year or month reads the data for its days: the rest of the reading is what is tried
            form = {**form, "split": [s for s in form["split"] if s not in (cg.YEAR, cg.MONTH)]}
            form["top"] = form["top"] if form["split"] else 0
            calculated = e.calculate(form, principal_id)
            answer = calculated.answer
            counted = form["operation"] in (gm.ROWS, gm.DIFFERENT)
            has_rows = any(value if counted else value is not None for _, value in calculated.rows)
            return None if answer.message_id is None and (not require_rows or has_rows) else answer
        finally:
            setattr(e._tls, mode, False)  # noqa: SLF001
            e._tls.catalogue = None  # noqa: SLF001

    # ---- click -------------------------------------------------------------------------------------------------------------

    def is_button(self, question: str, principal_id: str, conversation_id: str) -> bool:
        """Whether the text is, letter for letter, a button this server wrote for this conversation and still holds."""
        pending = self._pending.get((principal_id, conversation_id))
        return pending is not None and question.strip() in pending.shown

    def clicked(self, question: str, principal_id: str, conversation_id: str, *, learn: bool = True) -> Any:
        """The answer of a pressed button, or None when the text is no button of this conversation."""
        from autorag.engine.answer_engine import Answer, _Call

        key = (principal_id, conversation_id)
        pending = self._pending.get(key)
        word = question.strip()
        none = word == get_message("PLAN-SAY-NONE")
        if pending is None or not (none or word in pending.shown):
            self._pending.pop(key, None)
            return None
        del self._pending[key]
        e = self.engine
        if pending.access != e._ask_back._access(principal_id):  # noqa: SLF001 - rights changed: the buttons are gone
            return None
        if not none:
            catalogue = e.catalogue_now()
            if pending.mark != _mark(catalogue):  # the meaning of the reading may have changed: offer anew, no number
                e._tls.catalogue = None  # noqa: SLF001
                again = self.offer(pending.question, principal_id, conversation_id)
                if again is not None:
                    return again
                return e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-CHANGED",  # noqa: SLF001
                                        message=get_message("PLAN-SAY-CHANGED")))
            e._tls.catalogue = None  # noqa: SLF001
        if none and getattr(e._tls, "planner", None) is not None and not pending.thought \
                and self._mode() != "off":  # noqa: SLF001 - think once, then other readings
            more = self.offer(pending.question, principal_id, conversation_id, again=True, without=tuple(pending.shown))
            if more is not None and more.choices:
                return more
        if none:
            out = e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-NOTHING",  # noqa: SLF001
                                   message=get_message("PLAN-SAY-NOTHING")))
            e._record(principal_id, out, _Call(), {"declined_suggestions": True})  # noqa: SLF001
            return out
        form, sentence = pending.shown[word]
        e._tls.asked = pending.question  # noqa: SLF001 - the words the person used
        out = self._confirm(form, principal_id, conversation_id)
        if out.message_id:
            return out
        if learn and not pending.follow and word not in pending.notes:
            self._learn(pending.question, form, pending.learnt.get(word, {}), principal_id)
        catalogue = e.catalogue_now()
        e._tls.catalogue = None  # noqa: SLF001
        entries = self._listing(catalogue, principal_id)
        read_as = qp.two_lines(*qp.lines(form, entries, told=True, tied=_tied(out)))
        if pending.follow:
            return replace(out, read_note=_told(form, entries, sentence, _tied(out)))
        note = (pending.notes[word],) if word in pending.notes else ()
        return replace(out, note_texts=(*note, read_as, *out.note_texts))

    # ---- saved meanings ------------------------------------------------------------------------------------------------------

    def _meaning_store(self) -> "meanings.Store | None":
        store = getattr(self.engine, "_meanings", None)
        return store if store is not None and str(self._set("meanings")) == "on" else None

    def _now(self) -> Any:
        """(catalogue of the active generation, the whole list) or None."""
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        if not catalogue.entries:
            return None
        e._tls.catalogue = catalogue  # noqa: SLF001
        e._tls.ask_members = None  # noqa: SLF001 - the values are read for this person, now
        return catalogue, self._everything(catalogue)

    def _visible(self, rows: Sequence[Mapping[str, Any]], principal_id: str, catalogue: Any,
                 entries: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        """THE rule, for every place a meaning is shown, offered or used: this person may NOW see everything in it - every
        table and column (the check of the calculation) and the rows its values come from - and their own entry was saved
        under the rights they have now. Else it is left out whole. `entries`: the list cut by this person's rights."""
        e = self.engine
        mark = e._gate.rights_mark(principal_id) if rows else ""  # noqa: SLF001
        out = []
        for row in rows:
            own = row["status"] == meanings.PERSONAL and row["owner"] == principal_id
            if not row["rights"] or own and row["rights"] != mark or not meanings.open_to(row, entries):
                continue
            target = row["target"]
            try:
                if "form" in target:
                    e._plan_rights(catalogue, cg.read_plan(target["form"]), principal_id)  # noqa: SLF001
                # another person's word can be a value of a row: not shown to somebody whose rows are limited
                if row["status"] == meanings.PERSONAL and not own and self._rows_limited(row, principal_id, catalogue):
                    continue
                if not all((column, value.casefold()) in {(c, v.casefold()) for c, v in
                                                          self._values(catalogue, entries, value, principal_id)}
                           for column, value in meanings.said_values(target)):
                    continue
            except Exception:  # noqa: BLE001 - not checkable is not visible
                _LOG.warning("meaning_not_checkable id=%s", row["id"])
                continue
            out.append(row)
        return out

    def _rows_limited(self, row: Mapping[str, Any], principal_id: str, catalogue: Any) -> bool:
        tables = {i.rsplit(".", 1)[0] if "." in i else i for i in meanings.refs(row["target"])}
        return not all(pg.lets_every_row(self.engine._gate.row_filter(principal_id, path))  # noqa: SLF001
                       for path in mb.table_paths(tuple(tables), catalogue.source_id))

    def _usable(self, rows: Sequence[Mapping[str, Any]], question: str, principal_id: str, catalogue: Any,
                entries: Sequence[Mapping[str, Any]], everything: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        """The visible meanings on unchanged data. One that a Build made unfit is noted, so the reply can say so."""
        out = []
        for row in self._visible(rows, principal_id, catalogue, entries):
            if meanings.fits(row, everything):
                if self._sayable(row["target"], question, principal_id):  # at use: as a value that does not exist
                    out.append(row)
            else:
                self.engine._tls.stale_meaning = row["phrase"]  # noqa: SLF001 - words this person typed just now
        return out

    def _saved_words(self, question: str, principal_id: str, catalogue: Any, entries: Sequence[Mapping[str, Any]]
                     ) -> tuple[str, list[dict[str, str]], list[tuple[str, str]]]:
        """(the question with saved value words put in, readings word -> entry, filters the plan must have)."""
        store = self._meaning_store()
        rows = [] if store is None else [r for r in store.for_person(principal_id)
                                         if r["kind"] == meanings.WORD and meanings.says(question, r["phrase"])]
        if not rows:
            return question, [], []
        rows = self._usable(rows, question, principal_id, catalogue, entries, self._everything(catalogue))
        required: list[tuple[str, str]] = []
        for row in rows:
            target = row["target"]
            if "value" in target and meanings.says(question, row["phrase"]):
                question = meanings.put(question, row["phrase"], target["value"])
                required.append((target["entry"], target["value"]))
        most = int(self._set("question_plan_choices"))
        return question, meanings.readings([r for r in rows if "value" not in r["target"]], most), required

    def known(self, question: str, principal_id: str, conversation_id: str) -> Any:
        """A whole question whose reading was saved or published. Published and nothing speaks against it: the number,
        read fresh with this person's rights. The person's own: a card. Else None."""
        from autorag.engine.answer_engine import _Call

        e = self.engine
        e._tls.stale_meaning = ""  # noqa: SLF001
        store = self._meaning_store()
        if store is None:
            return None
        key = meanings.normal(question)
        rows = [r for r in store.for_person(principal_id) if r["kind"] == meanings.READING and r["phrase"] == key]
        now = self._now() if rows else None
        if now is None:
            return None
        catalogue, everything = now
        entries = self._listing(catalogue, principal_id)
        asked = dated(question, e._wall().date(), first=True)  # noqa: SLF001
        forms: list[dict[str, Any]] = []
        own = False
        for row in self._usable(rows, question, principal_id, catalogue, entries, everything):
            form = meanings.form_now(row, asked)
            if form is None:
                continue
            own = own or row["status"] == meanings.PERSONAL
            if form not in forms:
                forms.append(form)
        if not forms:
            return None
        e._tls.asked = question  # noqa: SLF001
        pair = (principal_id, conversation_id)
        if not own and len(forms) == 1 and str(self._set("meanings_answer_published")) == "on":
            out = self._confirm(forms[0], principal_id, conversation_id)
            if out.message_id:
                return out
            now_at = e.catalogue_now()
            e._tls.catalogue = None  # noqa: SLF001
            read_as = qp.two_lines(*qp.lines(forms[0], self._listing(now_at, principal_id), told=True, tied=_tied(out)))
            return replace(out, note_texts=(read_as, *out.note_texts))
        shown: dict[str, tuple[dict[str, Any], str]] = {}
        sentences: list[str] = []
        resources: list[str] = []
        by_id = {x["id"]: x for x in entries}
        hidden = e._hidden()  # noqa: SLF001
        for form in forms[: int(self._set("question_plan_choices"))]:
            try:
                plan = cg.read_plan(form)
                prepared = cg.prepare(catalogue, plan, operation_words=plan.operation)
            except cg.Refused:
                continue
            e._tls.catalogue = catalogue  # noqa: SLF001
            e._tls.trial_resources = []  # noqa: SLF001
            if self._computes(form, principal_id) is not None:
                continue
            sentence, value = qp.sentence(form, entries), qp.plan_words(form, entries)
            if value in shown or km.find_restricted(f"{value} {sentence}", hidden) or e._click_refuses(value, principal_id):  # noqa: SLF001
                continue
            shown[value] = (form, sentence)
            sentences.append(sentence)
            resources += self._used(catalogue, prepared.columns, by_id[form["column"]])
        if not shown:
            return None
        out = self._card(pair, _Pending(shown, question, e._ask_back._access(principal_id), _mark(catalogue)),  # noqa: SLF001
                         entries, sentences, resources)
        e._record(principal_id, out, _Call(), {"saved_meaning": True})  # noqa: SLF001
        return out

    def _learn(self, question: str, form: Mapping[str, Any], words: Mapping[str, str], principal_id: str) -> None:
        """The person said Yes: the reading and each explained word are saved for them. Never a number of the answer."""
        store = self._meaning_store()
        now = self._now() if store is not None else None
        if now is None:
            return
        _, everything = now
        self.engine._tls.catalogue = None  # noqa: SLF001
        conditions = self._set("condition_words")
        most = int(self._set("meanings_most_per_person"))
        target = meanings.reading_target(question, dated(question, self.engine._wall().date(), first=True), form)  # noqa: SLF001
        mark = self.engine._gate.rights_mark(principal_id)  # noqa: SLF001
        saved = [store.save(principal_id, question, meanings.READING, target, meanings.version_of(target, everything),
                            rights=mark, most=most)]
        for word, identifier in words.items():
            if meanings.may_be_saved(word, conditions):
                entry = {"entry": identifier}
                saved.append(store.save(principal_id, word, meanings.WORD, entry,
                                        meanings.version_of(entry, everything), rights=mark, most=most))
        self._audit_meaning("meaning_saved", principal_id, [i for i in saved if i is not None])

    def _audit_meaning(self, kind: str, principal_id: str, idents: Sequence[int]) -> None:
        """Who and which row; never the words and never a value."""
        write = getattr(self.engine, "_write", None)
        if write is not None and idents:
            write(kind, {"principal": principal_id, "meanings": list(idents)})

    def _said_as(self, row: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
        target = row["target"]
        if "form" in target:
            return qp.two_lines(*qp.lines(target["form"], entries))
        name = qp.said_name(target["entry"], entries)
        return f"{name} = {target['value']}" if "value" in target else name

    def saved(self, principal_id: str, rows: Sequence[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
        """A person's saved words (or `rows`) they may see now (`_visible`): in use, or no longer fitting the data."""
        store = self._meaning_store()
        if store is None:
            return []
        rows = store.own(principal_id) if rows is None else rows
        now = self._now() if rows else None
        if now is None:
            return []
        entries = self._listing(now[0], principal_id)
        out = []
        for row in self._visible(rows, principal_id, now[0], entries):
            if not self._sayable(row["target"], row["phrase"], principal_id):  # at showing: left out whole, exactly as
                continue  # an entry whose value does not exist
            out.append({"id": row["id"], "phrase": row["phrase"], "means": self._said_as(row, entries), "status": row["status"],
                        "state": meanings.IN_USE if meanings.fits(row, now[1]) else meanings.UNFIT})
        self.engine._tls.catalogue = None  # noqa: SLF001
        return out

    def unseen(self, principal_id: str) -> int:
        """How many of a person's own entries are left out; only the number is ever said."""
        return len(self._unseen(principal_id))

    def _unseen(self, principal_id: str) -> list[int]:
        store = self._meaning_store()
        rows = [] if store is None else store.own(principal_id)
        if not rows or self._now() is None:  # no database now: nothing is judged, so nothing is offered to be deleted
            return []
        seen = {r["id"] for r in self.saved(principal_id, rows)}
        return [r["id"] for r in rows if r["id"] not in seen]

    def forget_unseen(self, principal_id: str) -> bool:
        """The person removes all of their own entries they can no longer see."""
        store = self._meaning_store()
        gone = [i for i in self._unseen(principal_id) if store is not None and store.forget(principal_id, i)]
        self._audit_meaning("meaning_forgotten", principal_id, gone)
        return bool(gone)

    def forget(self, principal_id: str, ident: int) -> bool:
        store = self._meaning_store()
        if store is None or not store.forget(principal_id, ident):
            return False
        self._audit_meaning("meaning_forgotten", principal_id, [ident])
        return True

    def pairs(self, admin: str) -> dict[str, Any]:
        """For the Confirm page: draft pairs not decided yet, with the answer each would give THIS admin, and what is
        published. Nothing here is kept."""
        store = self._meaning_store()
        now = self._now() if store is not None else None
        if now is None:
            return {"drafts": [], "published": [], "words": []}
        catalogue, everything = now
        entries = self._listing(catalogue, admin)
        decided = store.shared()
        drafts = []
        for draft in self._drafts(admin, entries, decided, everything):
            self.engine._tls.catalogue = None  # noqa: SLF001
            answer = self.engine.calculate(draft["form"], admin).answer
            if not answer.message_id:
                drafts.append({**draft, "means": qp.two_lines(*qp.lines(draft["form"], entries)), "answer": answer.text})
        published = self.saved(admin, [r for r in decided if r["status"] == meanings.PUBLISHED])
        said = {r["phrase"] for r in decided if r["kind"] == meanings.WORD}
        own = store.rows("SELECT * FROM meanings WHERE status = ? AND kind = ?",  # type: ignore[union-attr]
                         (meanings.PERSONAL, meanings.WORD))
        words = [w for w in self.saved(admin, own) if w["state"] == meanings.IN_USE and w["phrase"] not in said]
        self.engine._tls.catalogue = None  # noqa: SLF001
        return {"drafts": drafts, "published": published,
                "words": list({(w["phrase"], w["means"]): w for w in words}.values())}

    def _drafts(self, admin: str, entries: Sequence[Mapping[str, Any]], decided: Sequence[Mapping[str, Any]],
                everything: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        done = [r["target"].get("form") for r in decided if meanings.fits(r, everything)]
        said = {r["phrase"] for r in decided if meanings.fits(r, everything)}
        most = int(self._set("meanings_pairs_shown"))
        found = meanings.drafts(entries, self._set("meanings_pair_wordings"), most + len(decided))
        return [d for d in found if meanings.normal(d["question"]) not in said
                and meanings.reading_target(d["question"], d["question"], d["form"])["form"] not in done][:most]

    def decide_pair(self, admin: str, key: str, choice: str, wording: str) -> str:
        """Yes (publish, in the draft's or the admin's own wording) or No. The pair is made again here from the data and the
        admin's rights; only its key comes from the page. "saved" or the message id of the refusal."""
        store = self._meaning_store()
        now = self._now() if store is not None else None
        if now is None:
            return "MEAN-GONE"
        catalogue, everything = now
        entries = self._listing(catalogue, admin)
        draft = next((d for d in self._drafts(admin, entries, store.shared(), everything) if d["key"] == key), None)
        if draft is None or choice not in ("yes", "no"):
            return "MEAN-GONE"
        said = " ".join(wording.split()) or draft["question"]
        if choice == "yes":
            conditions = self._set("condition_words")
            if (len(said) > int(self._set("meanings_wording_letters"))
                    or dated(said, self.engine._wall().date(), first=True) != said  # noqa: SLF001
                    or not meanings.same_conditions(said, draft["question"], conditions)
                    or km.find_restricted(said, self.engine._hidden())):  # noqa: SLF001
                return "MEAN-WORDING"
        status = meanings.PUBLISHED if choice == "yes" else meanings.REFUSED
        target = meanings.reading_target(said, said, draft["form"])
        ident = store.save("", said, meanings.READING, target, meanings.version_of(target, everything), status=status,
                           by=admin, rights=self.engine._gate.rights_mark(admin))  # noqa: SLF001
        self.engine._tls.catalogue = None  # noqa: SLF001
        self._audit_meaning("meaning_" + status, admin, [ident])
        return "saved"

    def share(self, admin: str, ident: int) -> str:
        """A person's saved word, published for everyone by an admin who may see what it points at."""
        store = self._meaning_store()
        now = self._now() if store is not None else None
        row = None if now is None else next((r for r in store.rows(  # type: ignore[union-attr]
            "SELECT * FROM meanings WHERE id = ? AND status = ? AND kind = ?",
            (ident, meanings.PERSONAL, meanings.WORD))), None)
        if row is None:
            return "MEAN-GONE"
        ok = meanings.fits(row, now[1]) and bool(  # type: ignore[index]
            self._visible([row], admin, now[0], self._listing(now[0], admin))) \
            and self._sayable(row["target"], row["phrase"], admin)  # type: ignore[index]
        self.engine._tls.catalogue = None  # noqa: SLF001
        if not ok:
            return "MEAN-GONE"
        made = store.save("", row["phrase"], meanings.WORD, row["target"], row["version"], status=meanings.PUBLISHED,  # type: ignore[union-attr]
                          by=admin, rights=self.engine._gate.rights_mark(admin))  # noqa: SLF001
        self._audit_meaning("meaning_published", admin, [made])
        return "saved"

    def unpublish(self, admin: str, ident: int) -> str:
        store = self._meaning_store()
        if store is None:
            return "MEAN-GONE"
        now = self._now()
        row = next((r for r in store.shared() if r["id"] == ident), None)
        seen = row is not None and now is not None and self._visible([row], admin, now[0], self._listing(now[0], admin))
        self.engine._tls.catalogue = None  # noqa: SLF001
        if not seen:  # an admin takes back what they may see
            return "MEAN-GONE"
        store.unpublish(ident)
        self._audit_meaning("meaning_unpublished", admin, [ident])
        return "saved"

    # ---- follow-up -----------------------------------------------------------------------------------------------------------

    def _confirm(self, form: Mapping[str, Any], principal_id: str, conversation_id: str) -> Any:
        """The answer of a confirmed reading; with a number it is what the next sentence may continue."""
        from autorag.engine.answer_engine import Answer

        e = self.engine
        out = e.calculate(form, principal_id).answer
        if form["year"] and out.message_id in set(self._set("question_plan_no_data")):
            newest = e.newest_day(form, principal_id)
            if newest is not None:
                months = language.load().months
                period, latest = (str(form["year"]), str(newest.year)) if not form["month"] else (
                    f"{months[form['month'] - 1].capitalize()} {form['year']}",
                    f"{months[newest.month - 1].capitalize()} {newest.year}")
                return e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-NO-PERIOD",  # noqa: SLF001
                                        message=get_message("PLAN-SAY-NO-PERIOD", period=period, newest=latest)))
        if out.message_id is None:
            key = (principal_id, conversation_id)
            self._confirmed[key] = followup.Confirmed(dict(form), principal_id, conversation_id,
                                                      _mark(e.catalogue_now()), e._wall())  # noqa: SLF001
            e._tls.catalogue = None  # noqa: SLF001
            while len(self._confirmed) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
                self._confirmed.popitem(last=False)
        return out

    def _whole(self) -> bool:
        return str(self._set("read_whole_sentence")) == "on"

    def forget_conversation(self, principal_id: str, conversation_id: str) -> None:
        for kept in (self._pending, self._confirmed, self._direct, self._refused):
            kept.pop((principal_id, conversation_id), None)

    def take_confirmed(self, principal_id: str, conversation_id: str) -> Any:
        """The last answered reading; every other answer of the conversation ends it. Whole sentence reading on: a confirmed
        reading stays available after a clarification until a new answer is confirmed."""
        key = (principal_id, conversation_id)
        direct = self._direct.pop(key, None)
        if self._whole():
            return direct or self._confirmed.get(key)
        return self._confirmed.pop(key, None) or direct

    def answered(self, question: str, principal_id: str, conversation_id: str, numbers: Sequence[Any]) -> None:
        """A number was shown without a card: the next sentence may continue it."""
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        e._tls.catalogue = None  # noqa: SLF001
        if not catalogue.entries:
            return
        self._direct[(principal_id, conversation_id)] = _Direct(
            question, tuple(numbers), e._ask_back._access(principal_id), _mark(catalogue), e._wall())  # noqa: SLF001
        while len(self._direct) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._direct.popitem(last=False)

    def _plan_of(self, direct: _Direct, principal_id: str, conversation_id: str, catalogue: Any,
                 entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> Any:
        """The plan of a direct answer: a reading of its question that gives exactly the numbers shown. Else None."""
        e = self.engine
        if (direct.access, direct.mark) != (e._ask_back._access(principal_id), _mark(catalogue)):  # noqa: SLF001
            return None
        asked = dated(direct.question, e._wall().date(), first=True)  # noqa: SLF001
        values = self._values(catalogue, entries, asked, principal_id)
        wanted = _as_numbers(direct.numbers)
        e._tls.quiet = True  # noqa: SLF001
        try:
            for form, _ in candidates(asked, entries, values, words)[: int(self._set("question_plan_choices")) ** 2]:
                e._tls.catalogue = None  # noqa: SLF001
                got = e.calculate(form, principal_id)
                if got.answer.message_id is None and _as_numbers([value for _, value in got.rows]) == wanted:
                    return followup.Confirmed(dict(form), principal_id, conversation_id, direct.mark, direct.at)
        finally:
            e._tls.quiet = False  # noqa: SLF001
            e._tls.catalogue = catalogue  # noqa: SLF001
        return None

    def follow(self, question: str, principal_id: str, conversation_id: str, last: Any) -> Any:
        """The reply to a sentence that continues the last confirmed reading; None: a question of its own."""
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        refused = self._refused.get((principal_id, conversation_id))
        settings = self._set("followup")
        back = rb.said(question, settings["back_references"])
        if last is None and refused is None and not back and not followup.opens_back(question, settings):
            return None
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        if not catalogue.entries:
            return None
        e._tls.catalogue = catalogue  # noqa: SLF001
        e._tls.ask_members = None  # noqa: SLF001
        access, mark = e._ask_back._access(principal_id), _mark(catalogue)  # noqa: SLF001
        entries = self._listing(catalogue, principal_id)
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        asked = dated(question, e._wall().date(), first=False)  # noqa: SLF001
        values = self._values(catalogue, entries, asked, principal_id)
        def said(message_id: str, text: str, **more: Any) -> Any:
            out = e._hidden_now_pass(e._worded(Answer(  # noqa: SLF001
                more.pop("route", ar.REFUSAL), message_id=message_id, message=text, **more)))
            e._record(principal_id, out, _Call(), {"follow_up": True})  # noqa: SLF001
            return out

        if isinstance(last, _Direct):
            last = None if not back and followup.own_question(asked, entries, values, words, settings) else \
                self._plan_of(last, principal_id, conversation_id, catalogue, entries, words)
        # "those": every filter and the period of the answer before stay, or there is no number
        if back and (last is None or last.form["top"]):
            e._tls.catalogue = None  # noqa: SLF001
            word = e._clean(", ".join(back))  # noqa: SLF001
            return said("FOLLOW-SAY-NOT-THOSE", get_message("FOLLOW-SAY-NOT-THOSE", words=word))
        if last is None and refused is None:  # nothing answered before: a fragment is never read on its own
            e._tls.catalogue = None  # noqa: SLF001
            if not self._is_fragment(question, entries, words, values):
                return None
            return said("FOLLOW-SAY-NOTHING-BEFORE", get_message("FOLLOW-SAY-NOTHING-BEFORE"))
        if last is None:  # nothing was shown: a continuation of a refused question is refused for the same reason
            e._tls.catalogue = None  # noqa: SLF001
            out, was, then = refused
            if (was, then) != (access, mark) or not self._is_fragment(question, entries, words, values):
                self._refused.pop((principal_id, conversation_id), None)
                return None
            e._record(principal_id, out, _Call(), {"follow_up": True})  # noqa: SLF001
            return out
        got = followup.read(last, asked, principal_id=principal_id, conversation_id=conversation_id, mark=mark,
                            now=e._wall(), entries=entries, values=values,
                            words=words, settings=self._set("followup"), whole=self._whole())  # noqa: SLF001
        e._tls.catalogue = None  # noqa: SLF001
        if got.kind == followup.NEW or (got.said and km.find_restricted(got.said, e._hidden())):  # noqa: SLF001
            return None

        if got.kind == followup.UNCLEAR:
            why = _cannot(question, words)
            return said(why or "FOLLOW-SAY-UNCLEAR", get_message(why) if why else got.said)
        form = dict(got.form or {})
        # the rule of the offer holds for what a follow-up names: never another figure in the place of a blocked one
        rule = plan_rules.no_substitute(asked, self._everything(catalogue), entries, words)
        if rule is not None and (not rule.allowed or form["column"] in rule.figures - rule.allowed):
            message_id, fields = _blocked(rule)
            return said(message_id, get_message(message_id, **{k: e._clean(v) for k, v in fields.items()}))  # noqa: SLF001
        of_rows = plan_rules.row_value(asked, form, self._everything(catalogue), words)
        if of_rows is not None:  # a follow-up never puts one column in the place of a row's value
            return said("PLAN-SAY-WORD-LEFT", get_message("PLAN-SAY-WORD-LEFT", words=of_rows[0]))
        known = {x["id"]: x for x in entries}
        forms, not_looked = self._placed(catalogue, form, values, known, principal_id,
                                         kept=[f["column"] for f in last.form["filters"]], question=asked)
        if not forms or any(plan_rules.unexplained_verbs(question, f, entries) or plan_rules.word_used_twice(asked, f, entries)
                            for f in forms):
            return said("FOLLOW-SAY-UNCLEAR", get_message("FOLLOW-SAY-UNCLEAR", words=question.strip(" ?.!")))
        if len(forms) > 1:  # the value stands in several places: asked, like a first question
            most = int(self._set("question_plan_choices"))
            usable = [f for f in forms if self._computes(f, principal_id) is None]
            shown_places = {qp.plan_words(f, entries): (f, qp.sentence(f, entries)) for f in usable[:most]}
            value = ", ".join(dict.fromkeys(x["value"] for x in form["filters"]))
            which = [get_message("PLAN-SAY-WHICH-PLACE", value=e._clean(value))]  # noqa: SLF001
            which += [get_message(i, **{k: e._clean(v) for k, v in fields.items()}) for i, fields in not_looked]  # noqa: SLF001
            for f in forms:
                if f not in usable:
                    which += self._cannot_filter(form, f, known)
            if len(usable) > most:
                which.append(get_message("PLAN-SAY-MORE-PLACES"))
            if not shown_places:
                return said("PLAN-SAY-WHICH-PLACE", " ".join(dict.fromkeys(which)))
            labels, common = qp.buttons({v: f for v, (f, _) in shown_places.items()}, entries)
            self._pending[(principal_id, conversation_id)] = _Pending(shown_places, question, access, mark,
                                                                     thought=True, follow=True)
            none = get_message("PLAN-SAY-NONE")
            return said(ASK, qp.two_lines(" ".join(dict.fromkeys(which)), [common] if common else []), route=ar.METRIC,
                        choices=(*map(ask_back.Choice, labels, shown_places), ask_back.Choice(none, none)))
        form = forms[0]
        for message_id, fields in not_looked:
            got = replace(got, said=f"{got.said} " + get_message(message_id,
                                                                **{k: e._clean(v) for k, v in fields.items()}))  # noqa: SLF001
        counted = known.get(form["column"], {}).get("table", "")
        near = e._hops(counted) if form["filters"] else {}  # noqa: SLF001
        far = any(f["column"].rsplit(".", 1)[0] not in near for f in form["filters"])  # a detour is asked, not taken
        if not self._whole() and not far and not not_looked and _letter_for_letter(question, last.form, form, entries):
            out = self._confirm(form, principal_id, conversation_id)
            return out if out.message_id else replace(out, read_note=_told(form, entries, got.said, _tied(out)))
        refusal = self._computes(form, principal_id)
        if refusal is not None:
            return said(refusal.message_id, refusal.message)
        value, none = qp.plan_words(form, entries), get_message("PLAN-SAY-NONE")
        if self._few(form, question, principal_id):  # a value carried on that too few people hold now: no card names it
            return None
        if e._click_refuses(value, principal_id):  # noqa: SLF001 - no such button: read as an ordinary sentence
            return None
        self._pending[(principal_id, conversation_id)] = _Pending({value: (form, got.said)}, question, access, mark,
                                                                 thought=True, follow=True)
        return said(ASK, get_message("PLAN-SAY-ONE", sentence=got.said), route=ar.METRIC,
                    choices=(ask_back.Choice(qp.buttons({value: form}, entries)[0][0], value), ask_back.Choice(none, none)))
