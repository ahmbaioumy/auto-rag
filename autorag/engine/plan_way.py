"""run-ask-plan: a calculation question the word reader does not answer exactly is READ as a plan of the catalogue and shown
for a click. Never a number before the click; after it the core calculates (`AnswerEngine.calculate`, the guarded path).

This module decides what is shown and keeps the shown readings of a conversation; it reads no data itself.
Hooks for later: `candidates` is the one place where plans are made (a model's plan goes first there, V2); `clicked` is the
one place where the answer of a confirmed reading leaves (wording of the result, follow-up questions)."""
from __future__ import annotations

import collections
import hashlib
import re
import threading
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import ask_back
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import metric_builder as mb
from autorag.engine import meaning_ranker
from autorag.engine import question_plan as qp
from autorag.engine.config import get_message

ASK = "PLAN-SAY-WHICH"  # the message id of a reply that only offers readings


@dataclass
class _Pending:
    shown: dict[str, tuple[dict[str, Any], str]]  # button value -> (plan, sentence)
    question: str
    access: object
    mark: str  # the catalogue the readings were made from


def _mark(catalogue: Any) -> str:
    """Changes when a name, a formula, a date column or a permission to calculate changes."""
    model = catalogue.model
    seen = repr((catalogue.entries, catalogue.model_fingerprint, model.tables, model.measures, model.dimensions))
    return hashlib.sha256(seen.encode("utf-8")).hexdigest()


def _other_date(question: str, entries: Sequence[Mapping[str, Any]]) -> tuple[str, str, str]:
    """(table, date used, date asked) when a verb of the question ("shipped") fits another date column than the one the
    table is counted by. Else ("", "", "")."""
    def stems(column: str) -> set[str]:
        return {_stem(t) for t in _tokens(" ".join(gm.words_of(column)))}

    verbs = {_stem(t) for w in re.findall(r"[^\W\d_]+", question) if w.casefold().endswith(("ed", "ing")) for t in _tokens(w)}
    names = {e["id"]: e["name"] for e in entries}
    for other in entries:
        table, column = other["table"], other["id"].split(".")[-1]
        if other["role"] != gm.R_DATE or not other["date"] or column == other["date"]:
            continue
        common = stems(table) | stems(other["date"]) | {_stem(w) for w in ("date", "time", "day", "at", "on")}
        if (stems(column) - common) & verbs:
            return names.get(table, table), names.get(f"{table}.{other['date']}", other["date"]), other["name"]
    return "", "", ""


def _whole_first(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> str:
    """"average order value": the table whose totals would have to be summed first, or "". A table that holds such a figure
    in one of its own columns (an invoice's Total) needs no sum."""
    text = question.casefold()
    if not any(_said(text, words["operations"][op]) for op in (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX)):
        return ""
    figures = ("value", "total", "amount")
    for table in entries:
        if table["kind"] != gm.TABLE:
            continue
        named = _tokens(" ".join(gm.words_of(table["name"])))
        if not named or not re.search(rf"(?<![\w-]){re.escape(' '.join(named))}s? (?:{'|'.join(figures)})s?(?![\w-])", text):
            continue
        own = {t for e in entries if e["table"] == table["table"] and e["kind"] != gm.TABLE
               for t in _tokens(" ".join(gm.words_of(e["id"].split(".")[-1])))}
        if not own & set(figures):
            return table["name"]
    return ""


def _nothing_called(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any]) -> list[str]:
    """The words of the question that name nothing this person can see."""
    table = next((e for e in entries if e["kind"] == gm.TABLE), None)
    if table is None:
        return []
    known = [w for e in entries for text in (e["name"], e["id"], e["table"], e["meaning"])
             for w in (*re.findall(r"[^\W_]+", text), *gm.words_of(text))]
    known += [w for part in ("operations", "roles", "numbers") for group in words[part].values() for w in group]
    known += [*words["split"], *words["rank"], *words["time"], *language.load().months]
    known += [w + "s" for w in known] + [w.removesuffix("s") for w in known]
    form = {"operation": gm.ROWS, "column": table["id"], "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
    return [w for w in qp.unused(question, form, entries, words, known) if not w.isdigit()]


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


def _dbg(text: str) -> None:
    import os
    with open(os.environ.get("MEANING_DEBUG", "meaning_debug.txt"), "a", encoding="utf-8") as out:
        out.write(text + "\n")


def _related(question: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """Question words that stand in the column or table name of a chosen column: they alone may explain silently."""
    named = [form["column"], *form["split"], *(f["column"] for f in form["filters"])]
    known = {str(entry["id"]): entry for entry in entries}
    terms = []
    for name in named:
        terms.extend((name, str(known.get(name, {}).get("name", ""))))
    stems = {_stem(t) for name in terms for part in re.split(r"[.*]", name)
             for t in _tokens(" ".join(gm.words_of(part)))}
    return [w for w in re.findall(r"[^\W\d_]+", question) if _stem(_tokens(w)[0]) in stems]


def terms_of(question: str, words: Mapping[str, Any], values: Sequence[str] = ()) -> list[str]:
    """What the meaning model is asked about: each word that could be the person's own name for a column or table, and each
    two such words side by side ("sales person"). Condition, operation, time and filler words and stored values are none."""
    lang = language.load()
    other = [*language.get_engine_setting("answer", "condition_words"), *words.get("harmless", ()), *lang.filler_words,
             *lang.latest_words, *lang.all_scope_words, *lang.months, *words["split"], *words["rank"], *words["time"]]
    other += [w for part in ("operations", "numbers") for group in words[part].values() for w in group]
    text = language.blank(question.casefold(), language.phrase_spans(question, [*values, *other], []))
    found = list(re.finditer(r"[^\W\d_]{2,}", text))
    pairs = [f"{a.group()} {b.group()}" for a, b in zip(found, found[1:]) if text[a.end():b.start()] in (" ", "-")]
    return list(dict.fromkeys([*(m.group() for m in found), *pairs]))


def _read_by_meaning(left: Sequence[str], targets: Sequence[str], scores: Mapping[str, Mapping[str, float]],
                     minimum: float, held: Mapping[str, set[str]]) -> list[tuple[str, str]]:
    """(word or two words, the column or table of the plan it is read as) for the left over words the model matches. Two
    words count only when together they fit at least as well as each of them alone. A word that stands in a table or
    column name of the data (`held`: id -> the name words) already means that: it is never read as another one."""
    named = set().union(*held.values()) if held else set()
    open_words = {w.casefold() for w in left}
    found: list[tuple[str, str]] = []
    for term in sorted(scores, key=lambda t: -len(t.split())):
        parts = term.split()
        if not open_words & set(parts):
            continue
        score, target = max((scores[term].get(t, -1.0), t) for t in targets)
        stems = {_stem(t) for part in parts for t in _tokens(part)}
        if (score < minimum or (stems & named) - held.get(target, set())
                or any(scores.get(part, {}).get(target, -1.0) > score for part in parts)):
            continue
        found.append((term, target))
        open_words -= set(parts)
    return found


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
               words: Mapping[str, Any], why: list[tuple[str, dict[str, str]]] | None = None, *,
               term_scores: Mapping[str, Mapping[str, float]] | None = None, minimum_meaning_score: float | None = None
               ) -> list[tuple[dict[str, Any], tuple[str, ...]]]:
    """Plans written by code for this question, best first, each with the words understood by the column's meaning. Only
    plans no check speaks against are returned. `values`: (column id, stored value) the person may see and the question says."""
    return [(form, explained) for form, explained, _ in _readings(question, entries, values, words, why,
                                                                  term_scores, minimum_meaning_score)]


def _readings(question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
              words: Mapping[str, Any], why: list[tuple[str, dict[str, str]]] | None,
              term_scores: Mapping[str, Mapping[str, float]] | None, minimum: float | None
              ) -> list[tuple[dict[str, Any], tuple[str, ...], tuple[tuple[str, str], ...]]]:
    """`candidates`, each with the (words, column or table id) pairs the sentence has to name. A reading that needs the
    meaning model always stands behind every reading the words alone give."""
    if language.unused_words(question, meant=()).two:
        if why is not None:
            why.append(("MSG-SEM-115", {}))
        return []
    usable = qp.listed(entries)
    scores = term_scores if term_scores and minimum is not None else {}
    fits: dict[str, float] = {}  # entry id -> the best score of a word of the question
    for term, found in scores.items():
        for identifier, score in found.items():
            if score >= minimum:
                fits[identifier] = max(score, fits.get(identifier, score))
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    text = question.casefold()
    asked_words = set(_tokens(question))
    asked_stems = {_stem(w) for w in asked_words}
    known = {e["id"]: e for e in entries}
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
    # then the group columns only the meaning model finds ("per employee")
    by_words = {i for _, i in named}
    named += sorted(((fits[e["id"]], e["id"]) for e in usable if e["group"] and e["id"] in fits and e["id"] not in by_words),
                    reverse=True)

    # a question the core would answer with another figure: no reading at all, and the reason
    whole = _whole_first(question, entries, words)
    table, used, other = _other_date(question, entries) if years or months or _said(text, words["time"]) else ("", "", "")
    if whole or other:
        if why is not None:
            why.append(("PLAN-SAY-PER-WHOLE", {"table": whole}) if whole
                       else ("PLAN-SAY-OTHER-DATE", {"table": table, "used": used, "asked": other}))
        return []

    held = {e["id"]: {_stem(t) for text in (e["name"], *e["id"].replace("*", ".").split("."), tables.get(e["table"], ""))
                      for t in _tokens(" ".join(gm.words_of(text)))} for e in entries}
    ranked = []
    for e in usable:
        explained = tuple(_said(text, words["roles"].get(e["role"], ())))
        weak = False  # named by the meaning model only
        if e["kind"] != gm.TABLE:  # the table's name alone names no column of it
            own = set(_tokens(" ".join(gm.words_of(e["id"].split(".")[-1].replace("*", " ")))))
            of_table = set(_tokens(tables.get(e["table"], e["table"]) + " " + " ".join(gm.words_of(e["table"]))))
            mine = {_stem(w) for w in own - of_table}  # one shared word of a long name ("order") names nothing
            weak = not (explained or len(mine & asked_stems) * 2 > len(mine))
            if weak and e["id"] not in fits:
                continue
        score = _score(asked_words, e, tables.get(e["table"], e["table"]), explained)
        if score > 0 or e["id"] in fits:
            ranked.append((score, e, explained, weak))
    ranked.sort(key=lambda item: (-item[0], -fits.get(item[1]["id"], -1.0)))

    by_column: dict[str, list[str]] = collections.defaultdict(list)
    for column, value in values:
        by_column[value.casefold()].append(column)

    out: list[tuple[bool, float, dict[str, Any], tuple[str, ...], tuple[tuple[str, str], ...]]] = []
    seen: list[dict[str, Any]] = []
    for score, entry, base_explained, weak in ranked:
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
                    silent = _related(question, form, entries)
                    targets = [entry["id"], *(s for s in split if s not in (cg.YEAR, cg.MONTH))]
                    read = [(w, entry["id"]) for w in base_explained]
                    in_meaning = {t: {_stem(x) for x in _tokens(str(known.get(t, {}).get("meaning", "")))} for t in targets}
                    for word in qp.unused(question, form, entries, words, (*base_explained, *silent)):
                        target = next((t for t in targets if {_stem(x) for x in _tokens(word)} & in_meaning[t]), "")
                        if target:
                            read.append((word, target))
                    left = qp.unused(question, form, entries, words, (*silent, *(w for w, _ in read)))
                    by_model = _read_by_meaning(left, targets, scores, minimum, held) if left and scores else []
                    read += by_model
                    explained = tuple(dict.fromkeys(w for w, _ in read))
                    if qp.unused(question, form, entries, words, (*silent, *explained)):
                        continue
                    # what only the meaning model names must have a word of the question behind it
                    read_as = {t for _, t in read}
                    if weak and entry["id"] not in read_as:
                        continue
                    if any(s not in by_words and s not in read_as for s in targets[1:]):
                        continue
                    # "unused" is judged above, with the words the meaning explains; "operation" below
                    if [c for c in qp.checks(question, form, entries, words) if c not in ("unused", "operation")]:
                        continue
                    if asked and operation not in asked and not (operation == gm.ROWS and ranking):
                        continue
                    weight = score + 0.1 * sum(f["column"].rsplit(".", 1)[0] == entry["table"] for f in chosen)
                    if by_model:
                        weight = min(scores[w].get(t, -1.0) for w, t in by_model)
                    out.append((bool(by_model), weight, form, explained, tuple(dict.fromkeys(read))))
    out.sort(key=lambda item: (item[0], -item[1]))
    return [(form, explained, read) for _, _, form, explained, read in out]


class PlanWay:
    def __init__(self, engine: Any, *, ranker: Any = None) -> None:
        self.engine = engine
        self._pending: collections.OrderedDict[tuple[str, str], _Pending] = collections.OrderedDict()
        self._ranker = ranker
        if ranker is None:
            try:
                self._ranker = meaning_ranker.MeaningRanker(engine._service)  # noqa: SLF001
            except Exception:  # without the model the words alone are used
                pass
        self._text_fingerprint: object = None
        self._text_by_id: dict[str, str] = {}
        self._preparing: threading.Thread | None = None
        try:
            catalogue = engine.catalogue_now()
            self._build_texts(catalogue)
        except Exception:
            pass  # startup stays available; the ranker has already logged its plain admin hint

    def close(self) -> None:
        close = getattr(self._ranker, "close", None)
        if callable(close):
            close()

    def _build_texts(self, catalogue: Any) -> None:
        generation = self.engine._store.active_generation() if self.engine._store is not None else None  # noqa: SLF001
        fingerprint = (generation, catalogue.model_fingerprint, id(catalogue) if not catalogue.model_fingerprint else None)
        if self._text_fingerprint == fingerprint:
            return
        if catalogue.meaning_texts:
            self._text_by_id = dict(catalogue.meaning_texts)
        else:
            self._text_by_id = {}
            for entry in catalogue.entries:
                if isinstance(entry, Mapping):
                    identifier, name, table, meaning = (str(entry["id"]), str(entry["name"]), str(entry["table"]),
                                                         str(entry.get("meaning", "")))
                else:
                    identifier, name, table, meaning = (str(entry.id), str(entry.name), str(entry.table), str(entry.meaning))
                self._text_by_id[identifier] = f"{name} of {table}. {meaning}"
        self._text_fingerprint = fingerprint
        prepare = getattr(self._ranker, "prepare", None)
        if callable(prepare):  # starting the model takes long: no start, page or question waits for it
            texts = tuple(self._text_by_id.values())

            def run() -> None:
                try:
                    prepare(texts)
                except Exception:  # the ranker has logged its plain admin hint; the words alone are used
                    pass

            self._preparing = threading.Thread(target=run, daemon=True, name="meaning-prepare")
            self._preparing.start()

    def _term_scores(self, catalogue: Any, visible: Sequence[Mapping[str, Any]], question: str, words: Mapping[str, Any],
                     values: Sequence[tuple[str, str]]) -> tuple[dict[str, dict[str, float]], float | None]:
        """One call to the meaning model for all words of the question. Missing or slow: {} and the words alone are used."""
        try:
            raw = self.engine._service.engine_setting("meaning_ranker", "minimum_score")  # noqa: SLF001
            minimum = float(raw["default"] if isinstance(raw, dict) else raw)
            terms = terms_of(question, words, [value for _, value in values])
            if not visible or not terms:
                return {}, None
            self._build_texts(catalogue)
            import time; began = time.monotonic()
            found = meaning_ranker.rank_visible_terms(terms, visible, self._ranker, self._text_by_id)
            _dbg(f"Q {question}\n  terms {len(terms)} names {len(visible)} {time.monotonic() - began:.3f}s")
            for t, f in zip(terms, found):
                _dbg(f"  {t}: " + ", ".join(f"{i} {s:.2f}" for i, s in sorted(f.items(), key=lambda x: -x[1])[:3]))
        except Exception:
            import traceback; _dbg(f"Q {question}\n" + traceback.format_exc())
            return {}, None
        return dict(zip(terms, found)), minimum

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

    def offer(self, question: str, principal_id: str, conversation_id: str, after: str = "") -> Any:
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
        entries = self._listing(catalogue, principal_id)
        visible_entries = qp.listed(entries)
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        values = self._values(catalogue, entries, question, principal_id)
        shown: dict[str, tuple[dict[str, Any], str]] = {}
        resources: list[str] = []
        sentences: list[str] = []
        known = {x["id"]: x for x in entries}
        most = int(self._set("question_plan_choices"))
        term_scores, minimum_score = self._term_scores(catalogue, visible_entries, question, words, values)
        why: list[tuple[str, dict[str, str]]] = []
        hidden = e._hidden()  # noqa: SLF001
        for f_, x_, r_ in _readings(question, entries, values, words, None, term_scores, minimum_score)[:6]:
            _dbg(f"  reading {f_['operation']} {f_['column']} split {f_['split']} filters {f_['filters']} read {r_} computes {self._computes(f_, principal_id)}")
        for w_ in [x for x in entries][:0]:
            pass
        for form, explained, read in _readings(question, entries, values, words, why, term_scores,
                                               minimum_score)[: most * most]:
            if len(shown) >= most:
                break
            try:
                plan = cg.read_plan(form)
                prepared = cg.prepare(catalogue, plan, operation_words=plan.operation)
            except cg.Refused:
                continue
            columns = [(table, column) for table, column in prepared.columns]
            e._tls.trial_resources = []  # noqa: SLF001
            sentence = qp.sentence(form, entries)
            value = qp.plan_words(form, entries)
            if not self._computes(form, principal_id):
                continue  # a reading the core would refuse is no button
            if explained:
                for target in dict.fromkeys(t for _, t in read):
                    said = ", ".join(w for w, t in read if t == target)
                    item = known[target]
                    if item["kind"] == gm.TABLE:
                        took = get_message("PLAN-SAY-TOOK-TABLE", words=said, table=item["name"])
                    else:
                        table_name = known.get(item["table"], {}).get("name", item["table"])
                        took = get_message("PLAN-SAY-TOOK", words=said, column=item["name"], table=table_name)
                    sentence = f"{sentence} {took}"
                value = f"{value} ({', '.join(explained)})"
            if value in shown or km.find_restricted(f"{value} {sentence}", hidden):
                continue
            shown[value] = (form, sentence)
            sentences.append(sentence)
            resources += [p + (f"/{column}" if column else "") for table, column in columns
                          for p in mb.table_paths((table,), catalogue.source_id)]
            resources += getattr(e._tls, "trial_resources", [])  # noqa: SLF001 - link, count and date columns too
            dated = known[form["column"]]["date"]
            if dated:
                resources += [f"{p}/{dated}" for p in mb.table_paths((known[form["column"]]["table"],), catalogue.source_id)]
        key = (principal_id, conversation_id)
        self._pending.pop(key, None)
        if not shown:
            return self._reason(question, principal_id, entries, words, why, values, after)
        if access != e._ask_back._access(principal_id) or (  # noqa: SLF001 - rights moved while the readings were made
                resources and not e._gate.check(principal_id, tuple(dict.fromkeys(resources))).allowed):  # noqa: SLF001
            return None
        self._pending[key] = _Pending(shown, question, access, mark)
        while len(self._pending) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._pending.popitem(last=False)
        none = get_message("PLAN-SAY-NONE")
        buttons = tuple(ask_back.Choice(v, v) for v in shown) + (ask_back.Choice(none, none),)
        text = (get_message("PLAN-SAY-ONE", sentence=sentences[0]) if len(sentences) == 1
                else get_message(ASK))
        return e._hidden_now_pass(Answer(  # noqa: SLF001
            ar.METRIC, message_id=ASK, message=text, choices=buttons, resources=tuple(dict.fromkeys(resources))))

    def _reason(self, question: str, principal_id: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
                why: Sequence[tuple[str, dict[str, str]]], values: Sequence[tuple[str, str]], after: str) -> Any:
        """The refusal that says why, when no reading can be offered."""
        from autorag.engine.answer_engine import Answer, _Call

        e = self.engine
        said = " ".join(value for _, value in values).casefold()
        if [w for w in _said(question, words["personal"]) if w not in said]:
            message_id, fields = "PLAN-SAY-PERSONAL", {}
        elif why:
            message_id, fields = why[0]
        elif after in set(self._set("question_plan_nothing_after")):
            unknown = _nothing_called(question, entries, words)
            if not unknown:
                return None
            message_id, fields = "PLAN-SAY-NOT-FOUND", {"words": ", ".join(unknown)}
        else:
            return None
        out = e._worded(Answer(ar.REFUSAL, message_id=message_id,  # noqa: SLF001
                               message=get_message(message_id, **{k: e._clean(v) for k, v in fields.items()})))  # noqa: SLF001
        return out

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
