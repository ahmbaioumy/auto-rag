"""run-ask-plan: a calculation question the word reader does not answer exactly is READ as a plan of the catalogue and shown
for a click. Never a number before the click; after it the core calculates (`AnswerEngine.calculate`, the guarded path).

This module decides what is shown and keeps the shown readings of a conversation; it reads no data itself.
Hooks for later: `candidates` is the one place where plans are made (a model's plan goes first there, V2); `clicked` is the
one place where the answer of a confirmed reading leaves (wording of the result, follow-up questions)."""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import ask_back
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import language
from autorag.engine import metric_builder as mb
from autorag.engine import question_plan as qp
from autorag.engine.config import get_message

ASK = "PLAN-SAY-WHICH"  # the message id of a reply that only offers readings


@dataclass
class _Pending:
    shown: dict[str, tuple[dict[str, Any], str]]  # button value -> (plan, sentence)
    question: str
    access: object


def _tokens(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[^\W_]+", text.casefold()):
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 2:
            word = word[:-1]
        out.append(word)
    return out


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


def candidates(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
               words: Mapping[str, Any]) -> list[tuple[dict[str, Any], tuple[str, ...]]]:
    """Plans written by code for this question, best first, each with the words understood by the column's meaning. Only
    plans no check speaks against are returned. `values`: (column id, stored value) the person may see and the question says."""
    usable = qp.listed(entries)
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    text = question.casefold()
    asked_words = set(_tokens(question))
    asked_stems = {_stem(w) for w in asked_words}
    asked = [op for op, group in words["operations"].items() if _said(text, group)]
    years = [int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", question)]
    months = [n for n, name in enumerate(language.load().months, 1) if _said(text, [name])]
    ranking = bool(_said(text, words["rank"]))
    splitting = ranking or bool(_said(text, words["split"]))
    top = 0
    if ranking:
        top = next((int(n) for n, group in words["numbers"].items() if _said(text, [n, *group])), 1)
    # group columns the question names: the column's own words, or its table for the column that labels the table
    named: list[tuple[float, str]] = []
    for e in usable:
        if not e["group"]:
            continue
        column = set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1]))))
        of_table = set(_tokens(tables.get(e["table"], e["table"]) + " " + " ".join(gm.words_of(e["table"]))))
        label = bool({"name", "title"} & column) or column <= (of_table | {"name", "title"})
        own = column - {"name", "title"} - of_table
        if own and {_stem(w) for w in own} <= asked_stems:
            named.append((2.0, e["id"]))
        elif label and of_table and of_table <= asked_words:
            named.append((1.5, e["id"]))
    named.sort(key=lambda item: -item[0])

    ranked = []
    for e in usable:
        explained = tuple(_said(text, words["roles"].get(e["role"], ())))
        if e["kind"] != gm.TABLE:  # the table's name alone names no column of it
            own = set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1].replace("*", " ")))))
            of_table = set(_tokens(tables.get(e["table"], e["table"]) + " " + " ".join(gm.words_of(e["table"]))))
            mine = {_stem(w) for w in own - of_table}  # one shared word of a long name ("order") names nothing
            if not (explained or len(mine & asked_stems) * 2 > len(mine)):
                continue
        score = _score(asked_words, e, tables.get(e["table"], e["table"]), explained)
        if score > 0:
            ranked.append((score, e, explained))
    ranked.sort(key=lambda item: -item[0])

    by_column: dict[str, list[str]] = collections.defaultdict(list)
    for column, value in values:
        by_column[value.casefold()].append(column)

    out: list[tuple[float, dict[str, Any], tuple[str, ...]]] = []
    seen: list[dict[str, Any]] = []
    for score, entry, explained in ranked:
        allowed = (*entry["operations"], *entry["waiting"])
        if entry["kind"] == gm.TABLE:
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
        for operation in operations:
            splits: list[list[str]] = [[]]
            if splitting:
                units = [u for u in (cg.YEAR, cg.MONTH) if _said(text, [u])]
                mine = [i for _, i in named if i != entry["id"] and not (entry["kind"] == gm.TABLE and
                                                                         i.rsplit(".", 1)[0] == entry["id"]
                                                                         and i.split(".")[-1].casefold() in ("name", "title"))]
                splits = [[u] for u in units[-1:]] or [[i] for i in mine[: int(words.get("splits_tried", 3))]]
                if not splits:
                    continue  # a split the question asks for and no column for it
            for split in splits:
                for chosen in filters:
                    form = {"operation": operation, "column": entry["id"], "filters": chosen, "split": split,
                            "year": years[0] if years else 0, "month": months[0] if months and years else 0,
                            "top": top if split else 0, "words_not_understood": [], "sure": "no"}
                    if form in seen or any(f["column"] == entry["id"] for f in chosen):
                        continue
                    seen.append(form)
                    if qp.unused(question, form, entries, words, (*explained, *_related(question, form))):
                        continue
                    # "unused" is judged above, with the words the meaning explains; "operation" below
                    if [c for c in qp.checks(question, form, entries, words) if c not in ("unused", "operation")]:
                        continue
                    if asked and operation not in asked and not (operation == gm.ROWS and ranking):
                        continue
                    weight = score + 0.1 * sum(f["column"].rsplit(".", 1)[0] == entry["table"] for f in chosen)
                    out.append((weight, form, explained))
    out.sort(key=lambda item: -item[0])
    return [(form, explained) for _, form, explained in out]


class PlanWay:
    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self._pending: collections.OrderedDict[tuple[str, str], _Pending] = collections.OrderedDict()

    def _set(self, key: str) -> Any:
        return self.engine._service.engine_setting("answer", key)  # noqa: SLF001

    def applies(self, out: Any) -> bool:
        return out.message_id is not None and out.message_id in set(self._set("question_plan_after"))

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

        return cg.listing(catalogue, allowed)

    def _values(self, catalogue: Any, entries: Sequence[Mapping[str, Any]], question: str,
                principal_id: str) -> list[tuple[str, str]]:
        """(column id, stored value) of the values the question says, read with this person's rights and row rules."""
        groups = {e["id"] for e in entries if e["group"]}
        columns = {d.id: f"{d.table}.{d.column}" for d in catalogue.model.dimensions}
        lowered = question.lower()
        found = [(columns[dim], value) for dim, value in self.engine._ask_back._members(principal_id)  # noqa: SLF001
                 if columns.get(dim) in groups and value.casefold() in lowered.casefold()
                 and language.may_stand(value, question, lowered) and _said(question, [value])]
        # a value inside a longer value said ("York" in "New York") is that longer value only
        return [(c, v) for c, v in found
                if not any(v.casefold() != other.casefold() and v.casefold() in other.casefold() for _, other in found)]

    def offer(self, question: str, principal_id: str, conversation_id: str) -> Any:
        """The reply that offers readings of the question, or None when nothing fits."""
        from autorag.engine.answer_engine import Answer

        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        if not catalogue.entries:
            return None
        e._tls.catalogue = catalogue  # noqa: SLF001 - the member list is read for this catalogue
        e._tls.ask_members = None  # noqa: SLF001
        entries = self._listing(catalogue, principal_id)
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        values = self._values(catalogue, entries, question, principal_id)
        shown: dict[str, tuple[dict[str, Any], str]] = {}
        resources: list[str] = []
        sentences: list[str] = []
        known = {x["id"]: x for x in entries}
        most = int(self._set("question_plan_choices"))
        for form, explained in candidates(question, entries, values, words)[: most * most]:
            if len(shown) >= most:
                break
            try:
                plan = cg.read_plan(form)
                prepared = cg.prepare(catalogue, plan, operation_words=plan.operation)
            except cg.Refused:
                continue
            columns = [(table, column) for table, column in prepared.columns]
            sentence = qp.sentence(form, entries)
            value = qp.plan_words(form, entries)
            if not self._computes(form, principal_id):
                continue  # a reading the core would refuse is no button
            if explained:
                took = get_message("PLAN-SAY-TOOK", words=", ".join(explained), column=known[form["column"]]["name"])
                sentence, value = f"{sentence} {took}", f"{value} ({', '.join(explained)})"
            if value in shown:
                continue
            shown[value] = (form, sentence)
            sentences.append(sentence)
            resources += [p + (f"/{column}" if column else "") for table, column in columns
                          for p in mb.table_paths((table,), catalogue.source_id)]
        key = (principal_id, conversation_id)
        self._pending.pop(key, None)
        if not shown:
            return None
        self._pending[key] = _Pending(shown, question, e._ask_back._access(principal_id))  # noqa: SLF001
        while len(self._pending) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._pending.popitem(last=False)
        none = get_message("PLAN-SAY-NONE")
        buttons = tuple(ask_back.Choice(v, v) for v in shown) + (ask_back.Choice(none, none),)
        text = (get_message("PLAN-SAY-ONE", sentence=sentences[0]) if len(sentences) == 1
                else get_message(ASK))
        return e._hidden_now_pass(Answer(  # noqa: SLF001
            ar.METRIC, message_id=ASK, message=text, choices=buttons, resources=tuple(dict.fromkeys(resources))))

    def _computes(self, form: Mapping[str, Any], principal_id: str) -> bool:
        """The guarded path up to the query (rights, links, formula), tried with nothing read, shown or recorded."""
        e = self.engine
        e._tls.trial = True  # noqa: SLF001
        try:  # a split by year or month reads the data for its days: the rest of the reading is what is tried
            form = {**form, "split": [s for s in form["split"] if s not in (cg.YEAR, cg.MONTH)]}
            form["top"] = form["top"] if form["split"] else 0
            return e.calculate(form, principal_id).answer.message_id is None
        finally:
            e._tls.trial = False  # noqa: SLF001
            e._tls.catalogue = None  # noqa: SLF001

    # ---- click -------------------------------------------------------------------------------------------------------------

    def clicked(self, question: str, principal_id: str, conversation_id: str) -> Any:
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
        if none:
            out = e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-NOTHING",  # noqa: SLF001
                                   message=get_message("PLAN-SAY-NOTHING")))
            e._record(principal_id, out, _Call(), {"declined_suggestions": True})  # noqa: SLF001
            return out
        form, _sentence = pending.shown[word]
        result = e.calculate(form, principal_id)
        if result.answer.message_id:
            return result.answer
        read_as = get_message("PLAN-SAY-READ-AS", plan=word)
        return replace(result.answer, note_texts=(read_as, *result.answer.note_texts))
