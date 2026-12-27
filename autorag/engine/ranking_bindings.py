"""run-top31: what a ranking question ("which X has the most Y", "top 3 X") leaves open or asks for that no reading can do.

Three rules, all from the question's words (settings `answer.ranking_bindings`) and the person's own list of entries:
- the smallest groups ("least", "worst"): no reading ranks upwards, so none is offered (the largest would be a wrong number);
- a winner inside every group ("the best product in each region"): not calculated, said as it is;
- "best", "top", "most money" with no figure named: WHICH figure is asked back, never one of them taken silently.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import question_plan as qp
from autorag.engine.config import get_engine_setting, get_message

ALL, MONEY = "all", "money"
_MEASURED = (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_PRICE, gm.R_SCORE, gm.R_STOCK)


def settings() -> Mapping[str, Any]:
    return get_engine_setting("answer", "ranking_bindings")


def _said(question: str, phrases: Sequence[str]) -> list[str]:
    text = question.casefold()
    return [p for p in phrases if re.search(rf"(?<![\w-]){re.escape(p)}(?![\w-])", text)]


def _tokens(text: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[^\W\d_]+", text.casefold())}


def _own(entry: Mapping[str, Any]) -> set[str]:
    return _tokens(" ".join(gm.words_of(entry["id"].split(".")[-1].replace("*", " "))))


def cannot(question: str, words: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
    """The message id of a ranking no reading can express; "" when there is none."""
    own = settings()
    text = question.casefold()
    for phrase in own["not_smallest_phrases"]:
        text = text.replace(phrase, " ")
    if _said(text, own["smallest_words"]):
        return "PLAN-SAY-NO-BOTTOM"
    if not _said(question, (*words["rank"], *words.get("rank_by_group", ()))):
        return ""
    if _said(question, own["each_group_phrases"]):
        return "PLAN-SAY-NO-PER-GROUP"
    groups = set().union(*(_own(e) for e in qp.listed(entries) if e["kind"] == gm.COLUMN and e["group"]), set())
    for word in own["per_words"]:  # "per region": a column that groups; "per order" is the two steps of a table's records
        after = re.findall(rf"(?<![\w-]){re.escape(word)} ([^\W\d_]+)", question.casefold())
        tables = set().union(*(_tokens(e["name"]) for e in entries if e["kind"] == gm.TABLE), set())
        if any(_tokens(w) & (groups - tables) for w in after):
            return "PLAN-SAY-NO-PER-GROUP"
    return ""


def counted_top(question: str) -> int:
    """"top 7": the number that stands behind a word for the first places; else the first place only."""
    words = "|".join(re.escape(w) for w in settings()["open_words"])
    found = re.search(rf"(?<![\w-])(?:{words}) (\d{{1,3}})(?![\w.,])", question.casefold())
    return int(found[1]) if found and int(found[1]) else 1


def _thing_words(table: str, entries: Sequence[Mapping[str, Any]]) -> set[str]:
    name = next((e["name"] for e in entries if e["id"] == table), table)
    return _tokens(name) | _tokens(" ".join(gm.words_of(table)))


def open_question(question: str, entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any], table: str) -> str:
    """ALL: "best"/"top" and no figure is named. MONEY: "money" and no one figure of money is named. "": the question says
    which figure, or does not rank. `table`: the table of the thing that is ranked."""
    own = settings()
    money = _said(question, own["money_words"])
    if not money and not _said(question, own["open_words"]) or not _said(question, words["rank"]):
        return ""
    if any(_said(question, group) for group in words["operations"].values()) or _said(question, words["figure_words"]):
        return ""
    for role, group in words["roles"].items():
        if [w for w in _said(question, group) if w not in money]:
            return ""
    asked = _tokens(question)
    for e in entries:
        if e["kind"] == gm.TABLE:  # "top customers by orders": another table's records are what is counted
            if e["id"] != table and _tokens(e["name"]) <= asked and not _tokens(e["name"]) <= _thing_words(table, entries):
                return ""
        elif e["role"] in _MEASURED and _own(e) - _thing_words(e["table"], entries) & asked:
            return ""
    return MONEY if money else ALL


def explained(question: str, words: Mapping[str, Any]) -> tuple[str, ...]:
    """The words of an open ranking that a button accounts for: the figure it names stands for them."""
    own = settings()
    money = _said(question, own["money_words"])
    return (*_said(question, own["open_words"]), *money, *(_said(question, own["money_verbs"]) if money else ()))


def figures(kind: str, table: str, by_name: bool, entries: Sequence[Mapping[str, Any]]
            ) -> tuple[list[tuple[Mapping[str, Any], str]], str]:
    """Every figure the things of `table` can be ranked by, as (entry, operation), line amounts first. `by_name`: the things
    are the rows of `table` themselves. Second: the name of a money figure that waits for the admin's Yes."""
    usable = qp.listed(entries)
    parents = {e["id"]: tuple(e.get("parents", ())) for e in entries if e["kind"] == gm.TABLE}

    def below(child: str, steps: int = 3) -> bool:
        return steps > 0 and any(p == table or below(p, steps - 1) for p in parents.get(child, ()))

    roles = (gm.R_AMOUNT,) if kind == MONEY else (gm.R_AMOUNT, gm.R_QUANTITY)
    measured = [e for e in usable if e["kind"] != gm.TABLE and (e["kind"] == gm.PRODUCT or (
        e["role"] in roles and e.get("basis") != "facts"))]
    under = [e for e in measured if below(e["table"])]
    mine = [e for e in measured if e["table"] == table]
    found = under if by_name and under else [*under, *mine]
    waiting = next((e["name"] for e in found if e["kind"] == gm.PRODUCT and gm.OP_SUM in e["waiting"]), "")
    ordered = sorted(found, key=lambda e: (e["kind"] != gm.PRODUCT, e["role"] != gm.R_AMOUNT))
    out = [(e, gm.OP_SUM) for e in ordered if gm.OP_SUM in e["operations"]]
    if kind == ALL:
        records = [e for e in usable if e["kind"] == gm.TABLE and (below(e["id"]) or not by_name and e["id"] == table)]
        out += [(e, gm.ROWS) for e in records if gm.ROWS in e["operations"]]
    return out, waiting if kind == MONEY else ""


def which_figure(question: str, found: Sequence[tuple[Mapping[str, Any], str]], entries: Sequence[Mapping[str, Any]]
                 ) -> tuple[str, dict[str, str]]:
    """The question back in words, with every figure by name."""
    tables = {e["id"]: e["name"] for e in entries if e["kind"] == gm.TABLE}
    named = []
    for entry, operation in found:
        name = entry["name"] if entry["kind"] == gm.TABLE else get_message(
            "PLAN-SAY-OF", column=entry["name"], table=tables.get(entry["table"], entry["table"]))
        named.append(get_message(f"PLAN-SAY-{operation.upper()}", name=name))
    said = _said(question, (*settings()["money_words"], *settings()["open_words"]))
    return "PLAN-SAY-WHICH-FIGURE", {"word": said[0] if said else "", "figures": "; ".join(named)}


def most_buttons() -> int:
    return int(get_engine_setting("answer", "question_plan_choices"))

