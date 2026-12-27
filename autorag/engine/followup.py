"""run-followup: the last CONFIRMED plan of a conversation and the next sentence give a new complete plan, "a question of
its own" or "unclear". Pure: nothing is read from a database, shown or calculated, and no model is asked. The caller shows the
new plan as a sentence and calculates only after the click, with the rights of that moment.

A question that is complete by itself takes over nothing. A sentence is a follow-up only when every word of it is understood;
otherwise the words are named and there is no plan."""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import plan_rules
from autorag.engine import question_plan as qp
from autorag.engine import wording
from autorag.engine.config import ConfigService, get_engine_setting, get_message

PLAN, NEW, UNCLEAR = "plan", "new", "unclear"
_UNITS = (cg.YEAR, cg.MONTH)


@dataclass(frozen=True)
class Confirmed:
    """The plan a person confirmed by a click, and what it belongs to. `mark`: changes with every new Build."""

    form: Mapping[str, Any]
    principal_id: str
    conversation_id: str
    mark: str
    at: _dt.datetime


@dataclass(frozen=True)
class Follow:
    kind: str  # PLAN, NEW or UNCLEAR
    form: dict[str, Any] | None = None
    kept: tuple[str, ...] = ()  # what comes from the last plan, as said
    words: tuple[str, ...] = ()  # the words that could not be applied
    said: str = ""  # PLAN: the full sentence for the click; UNCLEAR: what to tell the person


class _Unclear(Exception):
    def __init__(self, *words: str) -> None:
        super().__init__(*words)
        self.words = words


class _Text:
    """The sentence; every part understood is taken out by position."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.taken: list[tuple[int, int]] = []

    def take(self, phrases: Sequence[str]) -> list[str]:
        spans = language.phrase_spans(self.text, phrases, self.taken)
        self.taken += spans
        return [self.text[a:b] for a, b in sorted(spans)]

    def match(self, pattern: str) -> list[re.Match[str]]:
        found = [m for m in re.finditer(pattern, language.blank(self.text, self.taken), re.IGNORECASE)]
        self.taken += [m.span() for m in found]
        return found

    def rest(self) -> str:
        return language.blank(self.text, self.taken)


def _plain(name: str) -> str:
    return " ".join(gm.words_of(name)).casefold()


def _numbers(phrase: str) -> tuple[str, ...]:
    """A name in the singular and the plural."""
    if not phrase:
        return ()
    one = phrase.removesuffix("ies") + "y" if phrase.endswith("ies") else phrase.removesuffix("s")
    return (phrase, one, one + "s", one[:-1] + "ies" if one.endswith("y") else one + "es")


def _phrases(entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> dict[str, list[str]]:
    """phrase -> the catalogue ids it may name. A word that names an operation or a unit of time names no column."""
    reserved = {w for group in (*words["operations"].values(), words["time"], words["split"]) for w in group}
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    out: dict[str, list[str]] = {}
    for entry in entries:
        identifier = entry["id"]
        if entry["kind"] == gm.TABLE:
            names = [_plain(entry["name"]), _plain(identifier.split(".")[-1])]
        else:
            own = _plain(identifier.split(".")[-1].replace("*", " "))
            names = [_plain(entry["name"]), own]
            table = _plain(tables.get(entry["table"], entry["table"]))
            names += [f"{table} {n}" for n in names]
        for name in names:
            for phrase in _numbers(name):
                if phrase not in reserved and identifier not in out.setdefault(phrase, []):
                    out[phrase].append(identifier)
    return out


def _one(candidates: Sequence[str], known: Mapping[str, Mapping[str, Any]], home: str, said: str) -> str:
    """The one entry meant: a single candidate, else the single one of the plan's own table. Never a pick among several."""
    found = list(dict.fromkeys(candidates))
    if len(found) > 1:
        found = [i for i in found if known[i]["table"] == home]
    if len(found) != 1:
        raise _Unclear(said)
    return found[0]


def _labels(entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> dict[str, list[str]]:
    """What a split may be called: a group column, or a table that has one column that labels it."""
    groups = {e["id"] for e in entries if e["group"]}
    out = {phrase: [i for i in ids if i in groups] for phrase, ids in _phrases(entries, words).items()}
    for table in (e for e in entries if e["kind"] == gm.TABLE):
        label = [i for i in groups if i.rsplit(".", 1)[0] == table["id"]
                 and {"name", "title", _plain(table["id"])} & set(_plain(i.rsplit(".", 1)[-1]).split())]
        if len(label) == 1:
            for phrase in _numbers(_plain(table["name"])):
                out[phrase] = list(dict.fromkeys([*out.get(phrase, []), label[0]]))
    return {phrase: ids for phrase, ids in out.items() if ids}


def _is_new(text: str, values: Sequence[tuple[str, str]], phrases: Mapping[str, Any], words: Mapping[str, Any],
            settings: Mapping[str, Any]) -> bool:
    """A question of its own: it names a figure without pointing back, or opens like a question and either names a figure
    or does not point back at all."""
    probe = _Text(text)
    probe.take([value for _, value in values])
    switch = bool(probe.take(settings["switch"]))
    marker = bool(probe.take(settings["markers"])) or switch
    probe.match(rf"(?<![\w-])(?:{language.load().alternatives(words['split'])})\s+\w+(?:\s+(?:country|city|name))?")
    opener = bool(probe.take(settings["openers"]))
    roles = [w for group in words["roles"].values() for w in group]
    figure = bool(probe.take([*phrases, *roles]))
    if opener and not switch and (figure or not marker):
        return True
    return figure and not marker


def _points_back(text: str, values: Sequence[tuple[str, str]], words: Mapping[str, Any],
                 settings: Mapping[str, Any]) -> bool:
    """The sentence holds something a follow-up is made of."""
    probe = _Text(text)
    lang = language.load()
    made_of = [*settings["switch"], *settings["markers"], *settings["earlier_year"], *settings["later_year"],
               *settings["earlier_month"], *settings["later_month"], *settings["all_dates"], *settings["top_words"],
               *(w for group in words["operations"].values() for w in group), *lang.months,
               *(value for _, value in values), *get_engine_setting("answer", "condition_words")]
    return bool(probe.take(made_of) or probe.match(r"(?<!\d)(?:19|20)\d\d(?!\d)")
                or probe.match(rf"(?<![\w-])(?:{lang.alternatives(words['split'])})(?![\w-])"))


def opens_back(sentence: str, settings: Mapping[str, Any]) -> bool:
    """The sentence begins with a word that points back to another one."""
    opening = [*settings.get("markers", ()), *settings.get("switch", ())]
    lead = language.load().alternatives(opening)
    return bool(opening) and bool(re.match(rf"\s*(?:{lead})(?![\w-])", sentence, re.IGNORECASE))


def own_question(sentence: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
                 words: Mapping[str, Any], settings: Mapping[str, Any]) -> bool:
    return _is_new(sentence, values, _phrases(entries, words), words, settings) \
        or not _points_back(sentence, values, words, settings) \
        and not language.phrase_spans(sentence, [value for _, value in values])


def fragment(sentence: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
             words: Mapping[str, Any], settings: Mapping[str, Any]) -> bool:
    """A sentence that only continues another one: it begins with a word that points back and is no question of its own."""
    return opens_back(sentence, settings) and not _is_new(sentence, values, _phrases(entries, words), words, settings)


def _period(text: _Text, form: dict[str, Any], settings: Mapping[str, Any]) -> None:
    lang = language.load()
    units = lang.alternatives(lang.relative_units)
    for key, step, unit in (("earlier_year", -1, cg.YEAR), ("later_year", 1, cg.YEAR),
                            ("earlier_month", -1, cg.MONTH), ("later_month", 1, cg.MONTH)):
        for said in text.take(settings[key]):
            if not form["year"] or (unit == cg.MONTH and not form["month"]):
                raise _Unclear(said)
            if unit == cg.YEAR:
                form["year"] += step
            else:
                months = form["year"] * len(lang.months) + form["month"] - 1 + step
                form["year"], form["month"] = months // len(lang.months), months % len(lang.months) + 1
    relative = text.match(rf"(?<![\w-])(?:{lang.alternatives(lang.relative_prefixes)})\s+(?:{units})s?(?![\w-])")
    if relative:
        raise _Unclear(*(m.group(0) for m in relative))
    if text.take(settings["all_dates"]):
        form["year"], form["month"] = 0, 0
    years = text.match(r"(?<!\d)(?:19|20)\d\d(?!\d)")
    months = text.match(rf"(?<![\w-])(?:{lang.alternatives(lang.months)})(?![\w-])")
    for found in (years, months):
        if len(found) > 1:
            raise _Unclear(*(m.group(0) for m in found))
    if years:
        form["year"] = int(years[0].group(0))
    if months:
        if not form["year"]:
            raise _Unclear(months[0].group(0))
        form["month"] = lang.months.index(months[0].group(0).casefold()) + 1


def _filters(text: _Text, form: dict[str, Any], values: Sequence[tuple[str, str]],
             known: Mapping[str, Mapping[str, Any]], home: str) -> None:
    columns: dict[str, list[str]] = {}
    stored: dict[str, str] = {}
    for column, value in values:
        if column in known:
            columns.setdefault(value.casefold(), []).append(column)
            stored[value.casefold()] = value
    used: list[str] = []
    for said in text.take(list(stored.values())):
        candidates = columns[said.casefold()]
        filtered = [c for c in candidates if c in {f["column"] for f in form["filters"]}]
        found = list(dict.fromkeys(filtered or candidates))
        # several places: none is picked here; the rule of the filters (`PlanWay._placed`) asks with one button for each
        column = ([c for c in found if known[c]["table"] == home] or found)[0]
        if column in used:
            raise _Unclear(said)  # two values of one column: the plan has no "either"
        used.append(column)
        form["filters"] = [f for f in form["filters"] if f["column"] != column]
        form["filters"].append({"column": column, "value": stored[said.casefold()]})


def _split(text: _Text, form: dict[str, Any], entries: Sequence[Mapping[str, Any]],
           known: Mapping[str, Mapping[str, Any]], words: Mapping[str, Any], home: str) -> None:
    lang = language.load()
    labels = _labels(entries, words)
    names = lang.alternatives([*labels, *_UNITS])
    found = text.match(rf"(?<![\w-])(?:{lang.alternatives(words['split'])})\s+(?:{names})(?![\w-])")
    if len(found) > 1:
        raise _Unclear(*(m.group(0) for m in found))
    if not found:
        return
    said = found[0].group(0)
    what = next(n for n in sorted([*labels, *_UNITS], key=len, reverse=True) if said.casefold().endswith(n))
    if what in _UNITS:
        if not known[form["column"]]["date"]:
            raise _Unclear(said)
        form["split"] = [what]
    else:
        form["split"] = [_one(labels[what], known, home, said)]


def _top(text: _Text, form: dict[str, Any], words: Mapping[str, Any], settings: Mapping[str, Any]) -> str:
    lang = language.load()
    numbers = {word: int(n) for n, group in words["numbers"].items() for word in (n, *group)}
    number = rf"(?:\d+|{lang.alternatives(numbers)})"
    bottom = lang.alternatives(settings["bottom_words"])
    low = text.match(rf"(?<![\w-])(?:(?:{bottom})\s+{number}|{number}\s+(?:{bottom}))(?![\w-])")
    if low:
        raise _Unclear(*(m.group(0) for m in low))  # a plan can only keep the largest groups
    top = lang.alternatives(settings["top_words"])
    found = text.match(rf"(?<![\w-])(?:(?:{top})\s+{number}|{number}\s+(?:{top}))(?![\w-])")
    if len(found) > 1:
        raise _Unclear(*(m.group(0) for m in found))
    if not found:
        return ""
    said = found[0].group(0)
    value = next(w for w in said.casefold().split() if w.isdigit() or w in numbers)
    form["top"] = int(value) if value.isdigit() else numbers[value]
    return said


def _figure(text: _Text, form: dict[str, Any], entries: Sequence[Mapping[str, Any]],
            known: Mapping[str, Mapping[str, Any]], words: Mapping[str, Any], settings: Mapping[str, Any],
            home: str) -> None:
    """The operation and the thing calculated."""
    operations = {word: op for op, group in words["operations"].items() for word in group}
    said = text.take(list(operations))
    asked = list(dict.fromkeys(operations[w.casefold()] for w in said))
    if len(asked) > 1:
        raise _Unclear(*said)
    phrases = _phrases(entries, words)
    for role, group in words["roles"].items():
        for word in group:
            phrases.setdefault(word, [e["id"] for e in entries if e["role"] == role])
    named = text.take(list(phrases))
    candidates = [phrases[w.casefold()] for w in named]
    # a name of the split that is already there changes nothing
    targets = [(w, ids) for w, ids in zip(named, candidates) if not set(ids) & set(form["split"])]
    if len(targets) > 1:
        raise _Unclear(*(w for w, _ in targets))
    operation, column = form["operation"], form["column"]
    if targets:
        word, ids = targets[0]
        column = _one(ids, known, home, word) if column not in ids else column
    entry = known[column]
    allowed = (*entry["operations"], *entry["waiting"])
    if asked:
        operation = asked[0]
    if operation not in allowed:
        raise _Unclear(*(said or named))
    if column != form["column"] and any(f["column"] == column for f in form["filters"]) or column in form["split"]:
        raise _Unclear(*named)
    # "total?" on a sum that is split: the one figure without the groups
    if asked == [gm.OP_SUM] and form["operation"] == gm.OP_SUM and form["split"] and not targets:
        form["split"], form["top"] = [], 0
    form["operation"], form["column"] = operation, column


def _of_those(text: _Text, form: dict[str, Any], known: Mapping[str, Mapping[str, Any]], words: Mapping[str, Any],
              home: str) -> None:
    """"the total amount of those", after a count of records: their one amount."""
    if known[form["column"]].get("kind") != gm.TABLE:
        return
    total = words["operations"][gm.OP_SUM]
    probe = language.phrase_spans(text.rest(), total)
    amounts = [e["id"] for e in known.values() if e["table"] == home and e["role"] == gm.R_AMOUNT
               and e.get("kind") != gm.TABLE and gm.OP_SUM in e["operations"]]
    if probe and len(amounts) == 1:
        text.take([*total, *words["figure_words"]])
        form["column"], form["operation"] = amounts[0], gm.OP_SUM


def _kept(last: Mapping[str, Any], form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    known = {e["id"]: e for e in entries}

    def name(identifier: str) -> str:
        if identifier in _UNITS:
            return get_message(f"PLAN-SAY-{identifier.upper()}")
        entry = known[identifier]
        if entry["kind"] == gm.TABLE:
            return entry["name"]
        return get_message("PLAN-SAY-OF", column=entry["name"], table=known.get(entry["table"], entry)["name"])

    out = []
    if (last["operation"], last["column"]) == (form["operation"], form["column"]):
        counted = known[form["column"]]
        kept = counted["name"]
        if form["operation"] == gm.ROWS and counted.get("kind") == gm.TABLE:
            forms = wording.words(ConfigService())
            kept = wording.many(wording.one(kept, *forms), *forms)
        out.append(kept.lower())
    out += [f["value"] for f in last["filters"] if f in form["filters"]]
    month = language.load().months[last["month"] - 1].capitalize() if last["month"] else ""
    if last["year"] and last["month"] and (last["year"], last["month"]) == (form["year"], form["month"]):
        out.append(f"{month} {last['year']}")
    else:
        out += [month] if month and last["month"] == form["month"] else []
        out += [str(last["year"])] if last["year"] and last["year"] == form["year"] else []
    out += [get_message("PLAN-SAY-SPLIT", column=name(s)) for s in last["split"] if s in form["split"]]
    if last["top"] and last["top"] == form["top"]:
        out.append(get_message("PLAN-SAY-TOP", top=form["top"]))
    return tuple(out)


def _apply(sentence: str, last: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
           values: Sequence[tuple[str, str]], words: Mapping[str, Any], settings: Mapping[str, Any]) -> dict[str, Any]:
    known = {e["id"]: e for e in entries}
    form = {**last, "filters": [dict(f) for f in last["filters"]], "split": list(last["split"]),
            "words_not_understood": [], "sure": "no"}
    home = known[form["column"]]["table"]
    text = _Text(sentence)
    back = text.take(settings["back_references"])
    _filters(text, form, values, known, home)
    text.take(settings["switch"])
    _period(text, form, settings)
    _split(text, form, entries, known, words, home)
    _top(text, form, words, settings)
    held = text.take([w for w in get_engine_setting("answer", "condition_words") if w not in settings["markers"]])
    if held:
        raise _Unclear(*held)
    text.take(settings["markers"])
    if back:
        _of_those(text, form, known, words, home)
    _figure(text, form, entries, known, words, settings, home)
    if back and known[form["column"]]["table"] != home:
        raise _Unclear(*back)  # the kept period and filters belong to the records of the answer before
    rest = language.unused_words(text.rest(), also=(*settings["harmless"], *(settings["openers"] if back else ())))
    if rest:
        raise _Unclear(*rest.words, *rest.numbers, *rest.signs)
    if form["top"] and not form["split"]:
        raise _Unclear(sentence.strip(" ?.!"))
    if form == {**last, "words_not_understood": [], "sure": "no"}:
        raise _Unclear(sentence.strip(" ?.!"))  # nothing of it changes the plan
    return form


def read(last: Confirmed | None, sentence: str, *, principal_id: str, conversation_id: str, mark: str, now: _dt.datetime,
         entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]], words: Mapping[str, Any],
         settings: Mapping[str, Any],
         whole: bool = False) -> Follow:
    """THE function to call. `entries`: `catalogue.listing` cut by this person's rights NOW; `values`: (column id, stored
    value) of the values the sentence says, read with this person's rights; `words`: `question_plan.words_of_the_app`;
    `settings`: `answer.followup`."""
    # `whole` (answer.read_whole_sentence on): a stale or half visible context asks back instead of starting anew
    if last is None or (last.principal_id, last.conversation_id) != (principal_id, conversation_id):
        return Follow(NEW)
    if last.mark != mark or now - last.at > _dt.timedelta(minutes=settings["max_age_minutes"]):
        if not whole:
            return Follow(NEW)
        unclear = sentence.strip(" ?.!\t\r\n")
        return Follow(UNCLEAR, words=(unclear,),
                      said=get_message("FOLLOW-SAY-UNCLEAR", words=unclear))
    known = {e["id"] for e in entries}
    named = [last.form["column"], *(f["column"] for f in last.form["filters"]), *last.form["split"],
             last.form.get("per", "") if whole else ""]
    if any(i not in known for i in named if i and i not in _UNITS and i != cg.NONE):
        if not whole:
            return Follow(NEW)  # a part of the last plan is no longer visible to this person
        unclear = sentence.strip(" ?.!\t\r\n")
        return Follow(UNCLEAR, words=(unclear,),
                      said=get_message("FOLLOW-SAY-UNCLEAR", words=unclear))
    said = [value for _, value in values]
    phrases = _phrases(entries, words)
    back = language.phrase_spans(sentence, settings["back_references"])
    if not back and (_is_new(sentence, values, phrases, words, settings)
                     or not _points_back(sentence, values, words, settings) and not language.phrase_spans(sentence, said)):
        return Follow(NEW)
    try:
        form = _apply(sentence, last.form, entries, values, words, settings)
        if whole and plan_rules.validate_reading(sentence, form, entries, values, words,
                                       context={"inherited_form": last.form}):
            unclear = sentence.strip(" ?.\t\r\n")
            return Follow(UNCLEAR, words=(unclear,),
                          said=get_message("FOLLOW-SAY-UNCLEAR", words=unclear))
        # "different things" and "pieces" hold for the same count only
        if isinstance(form, dict) and form.get("counts") and (form["column"], form["operation"]) != (
                last.form["column"], last.form["operation"]):
            if whole:
                unclear = sentence.strip(" ?.!\t\r\n")
                return Follow(UNCLEAR, words=(unclear,),
                              said=get_message("FOLLOW-SAY-UNCLEAR", words=unclear))
            form = {k: v for k, v in form.items() if k not in ("counts", "of")}
    except _Unclear as unclear:
        return Follow(UNCLEAR, words=unclear.words,
                      said=get_message("FOLLOW-SAY-UNCLEAR", words=", ".join(unclear.words)))
    kept = _kept(last.form, form, entries)
    whole = qp.sentence(form, entries)
    if kept:
        whole = f"{whole} {get_message('FOLLOW-SAY-KEPT', parts=', '.join(kept))}"
    return Follow(PLAN, form=form, kept=kept, said=whole)
