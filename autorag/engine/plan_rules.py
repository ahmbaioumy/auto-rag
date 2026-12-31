"""Layer L5b: general rules of a reading that code applies to every plan, the model's too. Pure: nothing here reads a
database or calls a model. `entries` is `catalogue.listing` cut by the asking person's rights; a table entry carries `parents`
and `many` (parent table -> the column of this table by which several of its rows belong to one parent record)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_list
from autorag.engine import question_plan as qp
from autorag.engine.config import get_engine_setting

THINGS, PIECES = "things", "pieces"
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


def _said(question: str, words: Sequence[str]) -> list[str]:
    return [w for w in words if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", question, re.IGNORECASE)]


def _names_table(question: str, entry: Mapping[str, Any]) -> bool:
    return any(plan_list.found(question, name) for name, _ in plan_list.every_name(entry))


def name_column(entries: Sequence[Mapping[str, Any]], table: str) -> str:
    """The id of the one column that names a row of `table` and may be shown; "" when there is none or more than one (a
    person with a first and a last name)."""
    found = []
    of_table = set(plan_list.stems(" ".join(gm.words_of(table))))
    for entry in qp.listed(entries):
        if entry["table"] != table or entry["kind"] != gm.COLUMN or not entry["group"]:
            continue
        column = set(plan_list.stems(" ".join(gm.words_of(entry["id"].split(".")[-1]))))
        if column & {"name", "title"} and column <= of_table | {"name", "title"}:
            found.append(entry["id"])
    return found[0] if len(found) == 1 else ""


def ranked_number(question: str, words: Mapping[str, Any]) -> int:
    """The number bound to a rank word ("top 5", "best five", "the 3 most ..."); 0 when the question has none. A number
    anywhere else ("last 30 days", "over 3") is not one."""
    spelled = {w.casefold(): int(n) for n, group in words["numbers"].items() for w in group}
    number = rf"(\d{{1,4}}|{'|'.join(map(re.escape, spelled))})"
    either = lambda group: "|".join(map(re.escape, group))  # noqa: E731
    text = " ".join(question.casefold().split())
    found = re.search(rf"(?<![\w-])(?:{either(words['rank_before_number'])})[ -]{number}(?![\w.,:/%-]*\d)(?![\w%])", text) \
        or re.search(rf"(?:^|(?<![\w-])(?:{either(words['number_openers'])}) ){number} "
                     rf"(?:{either(words['rank_after_number'])})(?![\w-])", text)
    if not found:
        return 0
    value = spelled.get(found[1]) or int(found[1])
    return 0 if _YEAR.fullmatch(found[1]) else value


def only_ranked_numbers(question: str, words: Mapping[str, Any]) -> bool:
    """Whether every written number of the question, years aside, is the one bound to a rank word."""
    top = ranked_number(question, words)
    written = [n for n in re.findall(r"\d+", question) if not _YEAR.fullmatch(n)]
    return bool(top and written) and written == [str(top)]


def completed(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
              words: Mapping[str, Any], *, notation: bool = False) -> dict[str, Any]:
    """What the question says and a plan may not lose, written by code: the year and month, "the most" without a number is
    the first one, and a table named where a column is needed is its one name column."""
    form = dict(form)
    if notation:
        return form
    years = _YEAR.findall(question)
    if years and form.get("column") != cg.NONE:
        months = qp._months_named(question)  # noqa: SLF001
        form["year"], form["month"] = int(years[0]), months[0] if months else 0
    numbers = [w for n, group in words["numbers"].items() for w in (n, *group)]
    if form.get("split") and _said(question, words["rank"]) and not _said(question, numbers) \
            and not re.search(r"\d", _YEAR.sub(" ", question)):
        form["top"] = 1  # ties at the first place are all shown by the calculation
    tables = {e["id"] for e in entries if e["kind"] == gm.TABLE and not e["group"]}

    def column(identifier: str) -> str:
        return name_column(entries, identifier) or identifier if identifier in tables else identifier

    form["split"] = [column(s) for s in form.get("split", ())]
    form["filters"] = [{**f, "column": column(f["column"])} for f in form.get("filters", ())]
    # WHICH date is decided by the word of the question, never by the model
    chosen = date_choice(question, entries, form.get("column", ""))[0]
    form.pop("date", None)
    if chosen:
        form["date"] = chosen
    return form


def undefined(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[str]) -> list[str]:
    """Words of the question that state a condition ("late", "paid") and no name of the listed tables and columns and no
    value the person may see stands: they are named, and no number is shown. A verb whose family the layer has is judged
    with the plan instead (`unexplained_verbs`)."""
    said = _said(question, get_engine_setting("answer", "state_words"))
    known = [name for e in entries for name, _ in plan_list.every_name(e)] + list(values)
    known += [w for e in entries for w in e.get("verbs", ())]
    present = {word for family in verb_families().values() if any(_of_family(name, family) for name in known)
               or any(_table_of(e, family) for e in entries) for word in family["verbs"]}
    return [w for w in said if not any(plan_list.found(name, w) for name in known) and w not in present]


def verb_families() -> dict[str, Mapping[str, Sequence[str]]]:
    """Admin editable business events: the verb forms (`verbs`) and the nouns of the same event (`nouns`)."""
    return get_engine_setting("answer", "verb_families")


def pure_relationship_verbs() -> Sequence[str]:
    """Admin editable verbs that only say two tables belong together."""
    return get_engine_setting("answer", "pure_relationship_verbs")


def _of_family(text: str, family: Mapping[str, Sequence[str]]) -> bool:
    spoken = f"{text} {' '.join(gm.words_of(text))}"
    return any(plan_list.found(spoken, word) for word in (*family["verbs"], *family["nouns"]))


def _table_of(entry: Mapping[str, Any], family: Mapping[str, Sequence[str]]) -> bool:
    return entry["kind"] == gm.TABLE and (_of_family(entry["name"], family) or _of_family(entry["table"], family))


def _verb_stem(word: str) -> str:
    for ending in ("ing", "ed"):
        if word.endswith(ending) and len(word) > len(ending) + 2:
            word = word[: -len(ending)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "ls":
                word = word[:-1]
            break
    word = plan_list.stems(word)[0] if word else word
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def learnt_said(question: str, entry: Mapping[str, Any]) -> list[str]:
    """The learned verbs of an entry that the question says, word for word."""
    return _said(question, entry.get("verbs", ()))


def learnt_verbs(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """Learned verbs the plan stands for: of the table whose figure is counted, of the figure itself, and of the date that a
    period of the plan reads. A verb of another table, amount or date stays a word nobody has explained."""
    known = {entry["id"]: entry for entry in entries}
    counted = known.get(form.get("column", ""))
    if counted is None:
        return []
    mine = [counted, known.get(counted["table"], {})]
    if _dated_period(form):
        usual = counted.get("date", "")
        date = known.get(form.get("date") or (usual if "." in usual else f"{counted['table']}.{usual}"))
        if date is not None:
            mine.append(date)
    return list(dict.fromkeys(w for entry in mine for w in learnt_said(question, entry)))


def said_as_event(question: str, value: str, entries: Sequence[Mapping[str, Any]]) -> bool:
    """"shipped in 2005": a word that names a date column and stands right before a period is what happened on that day,
    never also the stored value of a state ("Shipped")."""
    stem = _verb_stem(value.casefold())
    if not any(e["role"] == gm.R_DATE and (stem in {_verb_stem(w.casefold()) for w in gm.words_of(e["id"].rsplit(".", 1)[-1])}
                                           or value.casefold() in e.get("verbs", ())) for e in entries):
        return False
    words = get_engine_setting("answer", "event_period_words")
    period = language.load().alternatives([*language.load().months])
    return bool(re.search(rf"(?<![\w-]){re.escape(value)}\s+(?:{'|'.join(map(re.escape, words))})\s+"
                          rf"(?:(?:{period})\s+(?:of\s+)?)?(?:19|20)\d\d(?!\d)", question, re.IGNORECASE))


def undated_state(question: str, value: str, table: str, entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """"expired in 2025" where the table has two dates or more and neither its name nor its learned verbs say the word:
    the names of those dates (which one the period means is not known). Empty: nothing to ask."""
    stem = _verb_stem(value.casefold())
    dates = [e for e in entries if e["role"] == gm.R_DATE and e["table"] == table]
    if len(dates) < 2 or not value.casefold().endswith("ed"):
        return []
    if any(stem in {_verb_stem(w.casefold()) for w in gm.words_of(e["id"].rsplit(".", 1)[-1])}
           or value.casefold() in e.get("verbs", ()) for e in dates):
        return []
    words = get_engine_setting("answer", "event_period_words")
    period = language.load().alternatives([*language.load().months])
    if not re.search(rf"(?<![\w-]){re.escape(value)}\s+(?:{'|'.join(map(re.escape, words))})\s+"
                     rf"(?:(?:{period})\s+(?:of\s+)?)?(?:19|20)\d\d(?!\d)", question, re.IGNORECASE):
        return []
    return [e["name"] for e in dates]


def date_choice(question: str, entries: Sequence[Mapping[str, Any]], column: str) -> tuple[str, bool]:
    """(the date column a verb of the question names, two fit): only dates of the counted table or its parent, and every word
    of the column's name must be said ("first purchase date" is not chosen by "purchased")."""
    counted = next((e for e in entries if e["id"] == column), None)
    if counted is None:
        return "", False
    tables = (counted["table"], *counted.get("parents", ()))
    families = verb_families().values()
    asked: set[str] = set()
    for word in re.findall(r"[^\W\d_]+", question.casefold()):
        family = [f for f in families if word in f["verbs"]]
        if family or word.endswith(("ed", "ing")):
            asked.add(_verb_stem(word))
        asked |= {_verb_stem(other) for f in family for other in (*f["verbs"], *f["nouns"])}
    filler = {_verb_stem(w) for w in ("date", "time", "day", "at", "on")}
    fit = []
    for entry in entries:
        if entry["role"] != gm.R_DATE or entry["table"] not in tables:
            continue
        roots = {_verb_stem(t) for t in plan_list.stems(" ".join(gm.words_of(entry["id"].rsplit(".", 1)[-1])))} - filler
        if roots and roots <= asked:
            fit.append(entry["id"])
    if not fit:  # no column name says it: a learned verb of a date does
        fit = [e["id"] for e in entries if e["role"] == gm.R_DATE and e["table"] in tables and learnt_said(question, e)]
    own = [i for i in fit if i.rsplit(".", 1)[0] == counted["table"]]
    fit = own or fit
    return (fit[0], False) if len(fit) == 1 else ("", len(fit) > 1)


def _dated_period(form: Mapping[str, Any]) -> bool:
    """A date column is only evidence of an event when a period reads it: without one, empty dates are not left out."""
    return bool(form.get("year") or form.get("month") or set(form.get("split", ())) & {cg.YEAR, cg.MONTH})


def date_problem(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> bool:
    """The date of the plan is not the one the question names, two fit, or another than the usual one with no period."""
    if _dated_period(form) and any(undated_state(question, f["value"], f["column"].rsplit(".", 1)[0], entries)
                                   for f in form.get("filters", ())):
        return True
    chosen, two = date_choice(question, entries, form.get("column", ""))
    if two or form.get("date", "") != chosen:
        return True
    counted = next((e for e in entries if e["id"] == form.get("column")), {})
    return bool(chosen) and not _dated_period(form) and chosen != f"{counted.get('table')}.{counted.get('date', '')}"


def _verbs(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[str]]:
    """(verbs of the question the plan accounts for, verbs it would silently drop)."""
    known = {entry["id"]: entry for entry in entries}
    used_ids = [form.get("column", ""), *(item.get("column", "") for item in form.get("filters", ())),
                *form.get("split", ()), form.get("per", "")]
    used = [known[identifier] for identifier in used_ids if identifier in known]
    used_tables = {entry["table"] for entry in used}
    values = [str(item.get("value", "")) for item in form.get("filters", ())]
    dated = form.get("date", "").rsplit(".", 1)[-1] if _dated_period(form) else ""
    good: list[str] = []
    bad: list[str] = []
    joining = {w.casefold() for item in form.get("filters", ()) for w in item.get("said", ())}  # "brands that contain honey"
    for family in verb_families().values():
        said = [w for w in _said(question, family["verbs"]) if w.casefold() not in joining]
        if not said:
            continue
        tables = {e["table"]: e for e in entries if _table_of(e, family)}
        roots = [t for t, e in tables.items() if not set(e.get("parents", ())) & set(tables)]  # an order and its lines
        by_date = bool(dated) and _of_family(dated, family)
        named = any(_of_family(e["name"], family) for e in used) or any(_of_family(v, family) for v in values)
        explained = by_date or named or bool(used_tables & set(tables))
        if explained and (by_date or len(roots) <= 1):
            good.extend(said)
        else:
            bad.extend(said)
    learnt = learnt_verbs(question, form, entries)
    good += learnt
    bad = [w for w in bad if w.casefold() not in learnt]
    pure = [w for w in _said(question, pure_relationship_verbs()) if w.casefold() not in joining]
    if pure:
        linked = any(parent in used_tables and entry["table"] in used_tables
                     for entry in entries for parent in entry.get("parents", ()))
        named_tables = {entry["table"] for entry in entries if entry["kind"] == gm.TABLE
                        and any(plan_list.found(question, name) for name, _ in plan_list.every_name(entry))}
        if linked and len(used_tables) > 1:
            good.extend(pure)
        elif len(named_tables) > 1:
            bad.extend(pure)
        elif len(used_tables) == 1 and form.get("filters"):
            good.extend(pure)
    return good, bad


def unexplained_verbs(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """Verbs of the question that no table, link, date or value of the plan stands for."""
    return list(dict.fromkeys(_verbs(question, form, entries)[1]))


def explained_verbs(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Verbs of the question the plan accounts for; none when any verb would be dropped."""
    good, bad = _verbs(question, form, entries)
    return () if bad else tuple(dict.fromkeys(good))


def asked_operations(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> list[str]:
    """The calculations the question's words ask for. A share word inside a column's own name ("fill percentage", "the
    average share") is that column, not the calculation - "percentage of ...", "share does ..." stays the calculation. A
    share is the whole calculation: a "total" or "how many" beside it says what is shared out."""
    text = question
    shares = {s for w in words["operations"][gm.SHARE] for s in plan_list.stems(w)}
    for entry in entries:
        name = " ".join(gm.words_of(entry["id"].split(".")[-1]))
        held = set(plan_list.stems(name))
        said = plan_list.found(text, name) if entry["kind"] == gm.COLUMN and held & shares else ""
        if said:
            follows = "" if len(held) > 1 else r"(?!\s+(?:of|does|do)\b)"
            text = re.sub(rf"(?<![\w-]){re.escape(said)}(?![\w-]){follows}", " ", text, flags=re.IGNORECASE)
    asked = [op for op, group in words["operations"].items() if _said(text, group)]
    return [gm.SHARE] if gm.SHARE in asked else asked


def validate_reading(original: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                     values: Sequence[tuple[str, str]], words: Mapping[str, Any],
                     context: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """Checks facts both readers must preserve before a plan can be offered."""
    known = {entry["id"]: entry for entry in entries}
    reasons: list[str] = []
    if unaccounted_words(original, form, entries, words):
        reasons.append("unused")
    if unexplained_verbs(original, form, entries):
        reasons.append("verb")
    if date_problem(original, form, entries):
        reasons.append("date")
    authorised = {(column, value.casefold()) for column, value in values}
    inherited_form = (context or {}).get("inherited_form", {})
    inherited = {(item.get("column", ""), str(item.get("value", "")).casefold())
                 for item in inherited_form.get("filters", ())}
    for item in form.get("filters", ()):
        if item.get("kind") and item.get("column") in known:  # a condition named by its column, written by code
            continue
        pair = (item.get("column", ""), str(item.get("value", "")).casefold())
        if (pair not in authorised and pair not in inherited) or pair[0] not in known:
            reasons.append("filter")
            continue
        value = str(item.get("value", ""))
        if pair not in inherited and not re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", original, re.IGNORECASE):
            reasons.append("filter")
    years = [int(year) for year in _YEAR.findall(original)]
    months = qp._months_named(original)
    if len(years) > 1 or len(months) > 1 or (years and form.get("year") != years[0]) \
            or (months and form.get("month") != months[0]) or (months and not years and not form.get("year")):
        reasons.append("period")
    return tuple(dict.fromkeys(reasons))


def unaccounted_words(original: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                      words: Mapping[str, Any]) -> tuple[str, ...]:
    """Words the model explicitly could not place, excluding ordinary language filler."""
    fillers = {word.casefold() for word in language.load().filler_words}
    known = {entry["id"] for entry in entries}
    out = []
    for phrase in form.get("words_not_understood", ()):
        said = plan_list.found(original, str(phrase))
        if not said:
            continue
        tokens = re.findall(r"[^\W_]+", said.casefold())
        if tokens and all(token in fillers for token in tokens):
            continue
        out.append(said)
    return tuple(dict.fromkeys(out))


_READING_FIELDS = ("operation", "column", "date", "year", "month", "top", "per", "counts", "of", "split", "filters",
                   "typed", "compare", "grain", "unit", "population",
                   "from", "to", "low", "things", "having", "parts")


def same_to_read(left: Mapping[str, Any], right: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> bool:
    """Compare calculation meaning while keeping groups from different tables distinct."""
    known = {entry["id"]: entry for entry in entries}

    def group(identifier: str) -> tuple[str, str]:
        entry = known.get(identifier, {})
        return (entry.get("table", ""), identifier)

    keys = tuple(key for key in _READING_FIELDS if key not in ("split", "filters", "typed", "compare"))
    if any(left.get(key, cg.NONE if key == "per" else 0 if key in ("year", "month", "top") else "") !=
           right.get(key, cg.NONE if key == "per" else 0 if key in ("year", "month", "top") else "") for key in keys):
        return False
    if sorted(group(item) for item in left.get("split", ())) != sorted(group(item) for item in right.get("split", ())):
        return False
    def filters(form: Mapping[str, Any]) -> list[tuple[str, str, str, str, str, str]]:
        return sorted((known.get(item.get("column", ""), {}).get("table", ""), item.get("column", ""),
                       item.get("op", "="), str(item.get("value", "")).casefold(), str(item.get("kind", "")),
                       str(item.get("raw", "")).casefold()) for item in form.get("filters", ()))
    if filters(left) != filters(right):
        return False

    def typed(form: Mapping[str, Any]) -> tuple[tuple[str, str, str], ...]:
        return tuple(sorted((str(column), str(value), str(kind)) for column, value, kind in form.get("typed", ())))

    def compared(form: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((str(column), str(operator)) for column, operator in form.get("compare", ())))

    return typed(left) == typed(right) and compared(left) == compared(right)


def shared_out(entries: Sequence[Mapping[str, Any]], group: str) -> list[Mapping[str, Any]]:
    """The tables whose records a share over this group counts when the question names no things: the group's own table;
    for the column that names a thing (a depot), the records that belong to it (its parcels)."""
    known = {e["id"]: e for e in entries}
    table = known[group]["table"]
    tables = [e for e in entries if e["kind"] == gm.TABLE]
    below = [e for e in tables if table in e.get("parents", ())]
    return below if below and plan_list.name_column(entries, table) == group else [e for e in tables if e["table"] == table]


_FIGURES = (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_PRICE, gm.R_SCORE, gm.R_STOCK)


@dataclass(frozen=True)
class NoSubstitute:
    """The figure the words fit best can not be calculated for this person: only `allowed` figures (their own or a confirmed
    name fits too) may be offered beside it."""

    target: Mapping[str, Any]
    why: str  # waits | unseen | not_summable
    word: str  # what the person called it
    operation: str
    figures: frozenset[str]
    allowed: frozenset[str]


def _figure(entry: Mapping[str, Any]) -> bool:
    return entry["kind"] == gm.PRODUCT or (entry["kind"] == gm.COLUMN and entry["role"] in _FIGURES)


def _own_name(question: str, entry: Mapping[str, Any], words: Mapping[str, Any], tables: str = "") -> str:
    """The word of the question that the figure's own name, or a name somebody confirmed or taught, holds; else ""."""
    table = " ".join((entry["table"], " ".join(gm.words_of(entry["table"])), tables))
    plain = set(plan_list.stems(" ".join((table, " ".join(words["figure_words"]), *language.load().filler_words))))
    names = [entry.get("name", ""), *(" ".join(gm.words_of(p)) for p in entry["id"].split(".")[-1].split("*"))]
    names += [w for w, origin, state in entry.get("names", ()) if state == "confirmed" or origin in ("learned", "admin")]
    held = {s for name in names for s in plan_list.stems(name)} - plain
    if entry.get("role") == gm.R_PRICE:  # a word that counts pieces ("units") never names a price
        held -= set(plan_list.stems(" ".join(words["roles"].get(gm.R_QUANTITY, ()))))
    return next((w for w in re.findall(r"[^\W\d_]+", question) if set(plan_list.stems(w)) <= held), "")


def no_substitute(question: str, everything: Sequence[Mapping[str, Any]], entries: Sequence[Mapping[str, Any]],
                  words: Mapping[str, Any]) -> NoSubstitute | None:
    """None: nothing to hold back. `everything`: the entries of the whole catalogue, `entries`: the person's part of it."""
    asked = [op for op, group in words["operations"].items() if _said(question, group)]
    if set(asked) & {gm.ROWS, gm.DIFFERENT}:
        return None
    operation = next((op for op in asked), gm.OP_SUM)
    figures = [e for e in everything if _figure(e)]
    # a table's name said in a question names the table, never a figure that happens to hold the same word
    tables = " ".join(f"{e['table']} {e['name']} {' '.join(gm.words_of(e['table']))}" for e in everything
                      if e["kind"] == gm.TABLE)

    def fit(entry: Mapping[str, Any]) -> tuple[bool, bool, bool]:
        role = bool(_said(question, words["roles"].get(entry["role"], ())))
        return bool(_own_name(question, entry, words, tables)), role, entry["kind"] == gm.PRODUCT

    best = max((fit(e) for e in figures), default=(False, False, False))
    if not best[0] and not best[1]:
        return None
    mine = {e["id"]: e for e in entries}

    def can(entry: Mapping[str, Any]) -> bool:
        ready, click, _ = plan_list.operations_of(mine[entry["id"]])
        return operation in (*ready, *click)

    for target in (e for e in figures if fit(e) == best):
        if target["id"] not in mine:
            why = "unseen"
        elif can(target):
            continue
        else:
            _, _, needs = plan_list.operations_of(mine[target["id"]])
            why = "waits" if operation in needs else "not_summable"
        said = _said(question, words["roles"].get(target["role"], ()))
        allowed = frozenset(e["id"] for e in figures
                            if e["id"] in mine and can(e) and _own_name(question, e, words, tables))
        allowed_all = frozenset(e["id"] for e in entries if e["id"] in mine and can(e)
                                and _own_name(question, e, words, tables))
        return NoSubstitute(target, why, said[0] if said else _own_name(question, target, words, tables), operation,
                            frozenset(e["id"] for e in figures), allowed_all or allowed)
    return None


def row_value(question: str, form: Mapping[str, Any], everything: Sequence[Mapping[str, Any]],
              words: Mapping[str, Any]) -> tuple[str, tuple[str, ...]] | None:
    """The value, cost, price, worth or total of a whole row, line or order is price times quantity, never one column of
    it: (the word said, the calculations that stand for it) when the question asks for it and the plan names a column that
    does not say it. A word learnt for a price explains nothing here; only the column's own name, one the admin gave or a
    word that says "one piece" does."""
    figure = _said(question, words["figure_words"])
    price = _said(question, words["roles"].get(gm.R_PRICE, ()))
    if not (figure or price) or set(asked_operations(question, everything, words)) & {gm.ROWS, gm.DIFFERENT}:
        return None
    known = {e["id"]: e for e in everything}
    entry = known.get(form["column"])
    if entry is None or entry["kind"] == gm.PRODUCT:
        return None
    tables = [e for e in everything if e["kind"] == gm.TABLE]
    named = {e["table"] for e in tables if any(plan_list.found(question, n) for n, _ in plan_list.every_name(e))}
    priced = {e["table"] for e in everything if e["kind"] == gm.COLUMN and e["role"] == gm.R_PRICE}

    def asked_of(product: Mapping[str, Any]) -> bool:
        # the lines themselves, or what they add up to (a parent with a price of its own is a thing beside them)
        whole = {product["table"], *(t for t in product.get("parents", ()) if t not in priced)}
        return bool(named & whole) or bool(figure) and product["table"] == entry["table"]

    products = [p for p in everything if p["kind"] == gm.PRODUCT and asked_of(p)]
    if not products:
        return None
    of_tables = " ".join((*(n for e in tables for n, _ in plan_list.every_name(e)),
                          *(" ".join(gm.words_of(e["table"])) for e in tables)))
    plain = set(plan_list.stems(" ".join((of_tables, *words["figure_words"], *words["roles"].get(gm.R_PRICE, ()),
                                          *words.get("harmless", ()), *language.load().filler_words))))
    given = [w for w, origin, state in entry.get("names", ()) if state == "confirmed" or origin == "admin"]
    column = " ".join(gm.words_of(entry["id"].split(".")[-1]))
    asked = set(plan_list.stems(question))
    if asked & (set(plan_list.stems(" ".join((column, *given)))) - plain):
        return None  # "the freight amount", "the buy price": the column itself is said
    if entry["role"] == gm.R_PRICE and _said(question, words.get("one_piece_words", ())):
        return None
    if entry["role"] == gm.R_QUANTITY and not price:  # "total units", "total items": a count of pieces, said so
        said = [*words["roles"].get(gm.R_QUANTITY, ()), *(w for w, _, _ in entry.get("names", ()))]
        if asked & (set(plan_list.stems(" ".join(said))) - plain):
            return None
    if set(plan_list.stems(column)) & set(plan_list.stems(" ".join(figure))) \
            and (entry["table"] in named or any(p["table"] == entry["table"] for p in products)):
        return None  # a column that is itself called "value" or "total", of the rows that are asked about
    products.sort(key=lambda p: p["table"] != entry["table"])
    return (figure or price)[0], tuple(p["id"] for p in products)


def _column_words(identifier: str) -> tuple[str, str]:
    table, _, column = identifier.rpartition(".")
    return table, " ".join(gm.words_of(column))


def _own_stems(identifier: str) -> frozenset[str]:
    """The column's own name without its table's words ("productName" of products is "name")."""
    table, column = _column_words(identifier)
    all_of = set(plan_list.stems(column))
    return frozenset(all_of - set(plan_list.stems(" ".join(gm.words_of(table)))) or all_of)


def meant_columns(question: str, columns: Sequence[str], entries: Sequence[Mapping[str, Any]],
                  figure_table: str) -> list[str]:
    """Of several columns that could be meant (a value stands in each, or they are called alike): those the question
    names; of them the one whose table it says beside the name; else the one of the figure's table. Nothing named, or no
    way to tell them apart: all of them, and the person chooses."""
    columns = list(dict.fromkeys(columns))
    if len(columns) < 2:
        return columns
    known = {e["id"]: e for e in entries}
    filler = set(plan_list.stems(" ".join((*language.load().filler_words, "of"))))
    asked = [s for s in plan_list.stems(question) if s not in filler]

    def names(identifier: str) -> list[list[str]]:
        entry = known.get(identifier)
        found = [_column_words(identifier)[1], *(n for n, _ in plan_list.every_name(entry) if entry)] if entry else \
            [_column_words(identifier)[1]]
        return [kept for kept in ([s for s in plan_list.stems(n) if s not in filler] for n in found) if kept]

    def weight(identifier: str) -> int:
        return max((len(n) for n in names(identifier) if set(n) <= set(asked)), default=0)

    best = max(weight(c) for c in columns)
    if not best:
        return columns
    columns = [c for c in columns if weight(c) == best]
    if len(columns) < 2:
        return columns

    def beside(identifier: str) -> bool:
        table = identifier.rpartition(".")[0]
        entry = known.get(table)
        called = [" ".join(gm.words_of(table)), *([n for n, _ in plan_list.every_name(entry)] if entry else [])]
        for t in ([s for s in plan_list.stems(n) if s not in filler] for n in called):
            for c in names(identifier):
                if t and len(c) == best and not set(t) & set(c):
                    for wanted in (t + c, c + t):
                        if any(asked[i:i + len(wanted)] == wanted for i in range(len(asked))):
                            return True
        return False

    return [c for c in columns if beside(c)] or [c for c in columns if c.rpartition(".")[0] == figure_table] or columns


def own_column(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Of two columns of one name, a group stands on the one in the figure's own table ("sales per product": the product
    written on the sale), unless the question names the other one's table beside it."""
    table = str(form.get("column", "")).rpartition(".")[0] or str(form.get("column", ""))
    groups = [e["id"] for e in entries if e.get("group") and e["kind"] == gm.COLUMN]
    split = []
    for column in form.get("split", ()):
        name = _column_words(column)[1].casefold() if column in groups else ""
        twin = [c for c in groups if c.rpartition(".")[0] == table and _column_words(c)[1].casefold() == name]
        if name and name not in ("name", "title", "id") and column.rpartition(".")[0] != table and len(twin) == 1 \
                and meant_columns(question, [column, twin[0]], entries, table) != [column]:
            column = twin[0]
        split.append(column)
    return {**form, "split": split}


def misplaced(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
              values: Sequence[tuple[str, str]]) -> bool:
    """A filter or a group of the plan stands in another column than the question says."""
    figure_table = str(form.get("column", "")).rpartition(".")[0] or str(form.get("column", ""))
    for chosen in form.get("filters", ()):
        columns = [c for c, v in values if v.casefold() == str(chosen["value"]).casefold()]
        if chosen["column"] in columns and chosen["column"] not in meant_columns(question, columns, entries, figure_table):
            return True
    groups = [e["id"] for e in entries if e.get("group") and e["kind"] == gm.COLUMN]
    for split in form.get("split", ()):
        if split in groups:
            alike = [c for c in groups if _own_stems(c) == _own_stems(split)]
            if split not in meant_columns(question, alike, entries, figure_table):
                return True
    return False


def word_used_twice(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One word said once that is both a stored value and the name of the date ("shipped in 2005"): [the reading by that
    date without the value, the reading by the value with the usual date], else []."""
    chosen = form.get("date", "")
    if not chosen or not _dated_period(form):
        return []
    roots = {_verb_stem(t) for t in plan_list.stems(_column_words(chosen)[1])}
    twice = [f for f in form.get("filters", ())
             if {_verb_stem(t) for t in plan_list.stems(str(f["value"]))} <= roots
             and len(_said_all(question, str(f["value"]))) == 1]
    if not twice:
        return []
    by_value = {k: v for k, v in form.items() if k != "date"}
    return [{**form, "filters": [f for f in form["filters"] if f not in twice]}, by_value]


def _said_all(question: str, word: str) -> list[str]:
    return re.findall(rf"(?<![\w-]){re.escape(word.casefold())}(?![\w-])", question.casefold())


def ordered(code: Sequence[Any], read: Sequence[Any]) -> list[Any]:
    """Code's plans and the model's (each (form, words)) in the order they are offered: when several figures fit and code
    reads the model's one too, the model does not choose which of them stands first."""
    figures = {form["column"] for form, _ in code}
    if read and len(figures) > 1 and read[0][0]["column"] in figures:
        return [*code, *read]
    return [*read, *code]


def _counted(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[str, str, str]:
    """(thing table, table of the pieces, column of the pieces that points at the thing) of a count over a table that holds
    several rows per thing; ("", "", "") for every other plan."""
    known = {e["id"]: e for e in entries}
    tables = {e["table"]: e for e in entries if e["kind"] == gm.TABLE}
    entry = known.get(form["column"])
    if entry is None:
        return "", "", ""
    used = [i.rsplit(".", 1)[0] if "." in i else i for i in (*form["split"], *(f["column"] for f in form["filters"]))
            if i not in (cg.YEAR, cg.MONTH)]
    if form["operation"] == gm.DIFFERENT:
        rows = tables.get(entry["table"], {})
        thing = [p for p, c in rows.get("many", {}).items() if c == entry["id"]]
        return (thing[0], entry["table"], entry["id"]) if thing else ("", "", "")
    if form["operation"] != gm.ROWS or entry["kind"] != gm.TABLE:
        return "", "", ""
    # the thing is counted through another table (split or filtered by what it does not belong to)
    own = plan_list.reach(entries, entry["table"], False)
    goal = next((t for t in used if t not in own), "")
    if goal:
        # only what stands above the pieces (books per branch): never turn a split by the pieces' own column into a reading
        through = [t for t, e in tables.items() if entry["table"] in e.get("many", {}) and t != goal and goal in e["parents"]]
        if len(through) == 1:
            return entry["table"], through[0], tables[through[0]]["many"][entry["table"]]
        return "", "", ""
    # the pieces are counted where the question names the thing ("customers" counted over orders)
    if _names_table(question, entry):
        return "", "", ""
    things = [(p, c) for p, c in entry.get("many", {}).items()
              if p in tables and p not in used and _names_table(question, tables[p])]
    return (things[0][0], entry["table"], things[0][1]) if len(things) == 1 else ("", "", "")


def counts_already(form: Mapping[str, Any], thing: str, entries: Sequence[Mapping[str, Any]]) -> bool:
    """This reading is the count of the records of `thing` itself."""
    return form["operation"] == gm.ROWS and any(e["id"] == form["column"] == thing and e["kind"] == gm.TABLE for e in entries)


def pieces(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
           words: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The readings of one plan: itself; or, for a count of a thing over a table with several rows per thing (copies, items,
    visits, orders of a customer), "different things" and "pieces" - both, never one alone, unless the question says
    "different" or the word for the piece."""
    thing, table, column = _counted(question, form, entries)
    if not thing:
        return [dict(form)]
    known = {e["id"]: e for e in entries}
    own = known[form["column"]]
    # a count of the thing's own table is already taken once per thing by the calculation
    things = dict(form) if own["kind"] == gm.TABLE and own["table"] == thing else \
        {**form, "operation": gm.DIFFERENT, "column": column}
    rows = next(e["id"] for e in entries if e["kind"] == gm.TABLE and e["table"] == table)
    of = next((e["id"] for e in entries if e["kind"] == gm.TABLE and e["table"] == thing), thing)
    things.update(counts=THINGS, of=of)
    each = {**form, "operation": gm.ROWS, "column": rows, "counts": PIECES, "of": of}
    if _said(question, words["operations"][gm.DIFFERENT]):
        return [things]
    if thing != table and _names_table(question, known[rows]):
        return [each]
    return [things, each]
