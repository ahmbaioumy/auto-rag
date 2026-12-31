"""The "Columns" part of the Confirm data page: one choice per column (use it / keep it hidden), grouped by table.

Pure HTML from `app_main.AdminKnowledge.columns()`: names, kinds of values and words only, never a value. One small form per column
(plain POST, no script), so a saved choice is one click; no table element, so a narrow screen never scrolls sideways. All texts
are catalogue ids."""

from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping

from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg

_KIND_KEYS = {"date": "UI-COLUMNS-KIND-DATE", "text": "UI-COLUMNS-KIND-TEXT", "whole": "UI-COLUMNS-KIND-WHOLE",
              "decimal": "UI-COLUMNS-KIND-DECIMAL", "yesno": "UI-COLUMNS-KIND-YESNO", "other": "UI-COLUMNS-KIND-OTHER"}


def value_kind(type_name: str, time_types: frozenset[str], group_types: frozenset[str]) -> str:
    """The catalogue id of the KIND of values a column of this declared type holds."""
    base = gm.base_type(type_name)
    if base in time_types:
        kind = "date"
    elif mg.is_integer_type(type_name):
        kind = "whole"
    elif mg.is_numeric_type(type_name):
        kind = "decimal"
    elif base in group_types:
        kind = "text"
    else:
        kind = "yesno" if base in ("bit", "bool", "boolean") else "other"
    return _KIND_KEYS[kind]


def choice_key(choice: str, type_key: str, proposal_kind: str = "") -> str:
    """The catalogue id of a choice. A key, group or other plain column is just "Use": no smallest or largest is made of it."""
    plain = proposal_kind in (gm.P_KEY, gm.P_GROUP, gm.P_OTHER)
    if choice == gm.USE and type_key != _KIND_KEYS["text"] and not plain:
        number = type_key in (_KIND_KEYS["whole"], _KIND_KEYS["decimal"])
        return "UI-COLUMNS-CHOICE-use-number" if number else "UI-COLUMNS-CHOICE-use"
    return "UI-COLUMNS-CHOICE-" + choice


def choice_text(say: Callable[..., str], choice: str, type_key: str, proposal_kind: str = "") -> str:
    """The words of one choice, escaped; "share of" names its column."""
    if choice.startswith((gm.OF, gm.ONLY)):
        return say(*named_choice(choice)[0], **named_choice(choice)[1])
    return say(choice_key(choice, type_key, proposal_kind))


def named_choice(choice: str) -> tuple[tuple[str], dict[str, str]]:
    """The text id and words of a choice that names a column ("share of") or a stored value ("only this version")."""
    if choice.startswith(gm.OF):
        return ("UI-COLUMNS-CHOICE-of",), {"column": choice[len(gm.OF):]}
    if choice.startswith(gm.ONLY):
        return ("UI-COLUMNS-CHOICE-only",), {"value": choice[len(gm.ONLY):]}
    return ("UI-COLUMNS-CHOICE-" + choice,), {}


def offered(proposal: Any) -> list[str]:
    """The choices a page shows for one column, "Keep hidden" last."""
    if proposal.kind == gm.P_VERSION:
        return list(proposal.allowed)
    return [c for c in proposal.allowed if c.startswith(gm.OF)] + [
        c for c in (gm.SUM, gm.AVG, gm.LAST, gm.AMOUNT, gm.EACH, gm.USE) if c in proposal.allowed] + [gm.HIDDEN]


def default_choice(proposal: Any, stored: str) -> str:
    """What the page preselects: the admin's choice, else a CLEAR proposal; doubtful and personal ones start as "Keep hidden"."""
    if stored:
        return stored
    return proposal.proposal if proposal.certainty == gm.CLEAR and proposal.proposal else gm.HIDDEN


def columns_section(data: Mapping[str, Any], t: Callable[..., str], form_guard: str, *, time_types: frozenset[str],
                    group_types: frozenset[str], search_from: int, search: str = "", saved: str = "") -> str:
    """`t` = catalogue text (not escaped). `form_guard`: the hidden anti-forgery field every form carries (admin_pages._hidden)."""
    say = lambda key, **values: escape(t(key, **values))  # noqa: E731
    heading = "<h2>{}</h2>".format(say("UI-COLUMNS-HEADING"))
    total = sum(len(entries) for _, entries in data["tables"])
    if not total and not data["protected"]:
        return heading + "<p>{}</p>".format(say("UI-COLUMNS-NOTHING"))
    out = [heading, "<p>{}</p>".format(say("UI-COLUMNS-HELP"))]  # one fold per table, with its counts
    if total >= search_from:
        out.append('<form method="get" action="/admin/data"><label for="column-search">{}</label><input id="column-search" '
                   'name="q" type="search" value="{}"><button type="submit">{}</button></form>'.format(
                       say("UI-COLUMNS-SEARCH"), escape(search), say("UI-COLUMNS-SEARCH-BUTTON")))
    wanted = search.strip().casefold()
    number = 0
    for table, entries in data["tables"]:
        cards, hidden, unused = [], [], []
        for entry in entries:
            number += 1
            proposal = entry["proposal"]
            if wanted and not any(wanted in text.casefold() for text in (proposal.subject, proposal.name, *entry["words"])):
                continue
            # protected is not asked, nor is any other doubt that "not used" answers safely: folded, open to change
            card = _card(number, entry, say, form_guard, time_types, group_types, quiet=quiet(entry) and not wanted)
            (hidden if folded(entry) and not wanted else unused if quiet(entry) and not wanted else cards).append(card)
        if hidden:
            cards.append(hidden_fold(hidden, say))
        if unused:
            cards.append("<details><summary>{}</summary>{}</details>".format(say("UI-COLUMNS-NOT-USED", n=len(unused)), "".join(unused)))
        if cards:
            decided = sum(1 for e in entries if e["choice"])
            recommended, waiting, kept = counts(entries)
            holds = any(saved and e["proposal"].subject == saved for e in entries)  # the table just saved stays open
            out.append('<details{}{}><summary>{} <span class="muted">{}</span></summary>{}</details>'.format(
                ' id="saved"' if holds else "", " open" if holds or wanted else "",
                say("UI-COLUMNS-TABLE-SUMMARY", table=gm.spoken(table.split(".")[-1]), total=len(entries),
                    recommended=recommended, waiting=waiting, decided=decided, hidden=kept),
                say("UI-COLUMNS-RAW", name=table), "".join(cards)))
    if data["protected"]:
        items = "".join("<li>{}</li>".format(escape(name) if name else say("UI-ADMIN-PROTECTED-COLUMN", number=n))
                        for n, name in enumerate(data["protected"], 1))
        out.append("<details><summary>{} ({})</summary><ul>{}</ul></details>".format(
            say("UI-COLUMNS-PROTECTED"), len(data["protected"]), items))
    return "".join(out)


def open_count(data: Mapping[str, Any]) -> int:
    """Columns the page still asks the admin about: not decided, and not hidden."""
    return sum(sum(counts(entries)[:2]) for _table, entries in data["tables"])


def folded(entry: Mapping[str, Any]) -> bool:
    """Protected is not asked: such a column's line stays folded, one click opens it. The one rule of both pages."""
    proposal = entry["proposal"]
    return bool(proposal.kind == gm.P_PERSONAL and proposal.certainty == gm.CLEAR and not entry["choice"])


def quiet(entry: Mapping[str, Any]) -> bool:
    """A doubt that "not used" answers safely (`gm.ASKED`): the column is not asked, it is simply not used until opened."""
    proposal = entry["proposal"]
    return proposal.certainty != gm.CLEAR and proposal.kind not in gm.ASKED and not entry["choice"]


def hidden_fold(cards: list[str], say: Callable[..., str]) -> str:
    key = "UI-COLUMNS-HIDDEN-ONE" if len(cards) == 1 else "UI-COLUMNS-HIDDEN"
    return "<details><summary>{}</summary>{}</details>".format(say(key, n=len(cards)), "".join(cards))


def hidden_columns(entries: list[Mapping[str, Any]], start: int, say: Callable[..., str], form_guard: str, *,
                   time_types: frozenset[str], group_types: frozenset[str]) -> str:
    """The fold of one table's possibly personal columns, for another page: the same cards, saved the same way."""
    cards = [_card(start + n, e, say, form_guard, time_types, group_types) for n, e in enumerate(entries, 1) if folded(e)]
    return hidden_fold(cards, say) if cards else ""
def counts(entries: Any) -> tuple[int, int, int]:
    """(recommended, waiting for you, hidden) of the undecided columns: the one count of the whole page. Hidden = possibly
    personal or too few values: not asked, so not "waiting"."""
    open_ = [e for e in entries if not e["choice"]]
    kept = [e for e in open_ if e["proposal"].kind in (gm.P_PERSONAL, gm.P_FEW_VALUES) or quiet(e)]
    recommended = sum(1 for e in open_ if e not in kept and _recommended(e["proposal"]))
    return recommended, len(open_) - len(kept) - recommended, len(kept)


def _recommended(proposal: Any) -> bool:
    """What the page's one button confirms (generated_measures.confirm_all_clear)."""
    return bool(proposal.certainty == gm.CLEAR and proposal.proposal and not proposal.decision)


def _card(number: int, entry: Mapping[str, Any], say: Callable[..., str], form_guard: str, time_types: frozenset[str],
          group_types: frozenset[str], *, quiet: bool = False) -> str:
    proposal, stored = entry["proposal"], entry["choice"]
    kind = value_kind(entry["type"], time_types, group_types)
    ident = "column-{}".format(number)
    status = (say("UI-COLUMNS-DECIDED", choice=_unescaped(choice_text(say, stored, kind, proposal.kind))) if stored else say("UI-COLUMNS-NOT-ASKED" if quiet else "UI-COLUMNS-WAITING"))
    head = ('<p><strong>{}</strong> <span class="muted">{}</span></p><p>{} {}. {}</p><p>{}</p>').format(
        escape(proposal.name), say("UI-COLUMNS-RAW", name=proposal.column), say("UI-COLUMNS-KIND"), say(kind),
        escape(proposal.reason), status)
    choices = offered(proposal)
    selected = default_choice(proposal, stored)
    options = "".join('<option value="{}"{}>{}</option>'.format(escape(c), " selected" if c == selected else "", choice_text(say, c, kind, proposal.kind))
                      for c in choices)
    dates = ""
    if proposal.date_columns:
        dates = ('<label for="{0}-date">{1}</label><select id="{0}-date" name="time_column"><option value="">{2}</option>{3}'
                 '</select>').format(ident, say("UI-COLUMNS-DATE"), say("UI-COLUMNS-DATE-NONE"), "".join(
                     '<option value="{0}"{1}>{0}</option>'.format(escape(d), " selected" if d == entry["time_column"] else "")
                     for d in proposal.date_columns))
    return ('<article class="card" id="{0}">{1}<form method="post" action="/admin/data/column">{2}'
            '<input type="hidden" name="subject" value="{3}">'
            '<label for="{0}-choice">{4}</label><select id="{0}-choice" name="choice">{5}</select>'
            '<label for="{0}-words">{6}</label><input id="{0}-words" name="words" type="text" value="{7}">'
            '<p class="muted">{8}</p>'
            '<label for="{0}-name">{9}</label><input id="{0}-name" name="name" type="text" value="{10}">'
            '{11}<p><button type="submit">{12}</button></p></form></article>').format(
                ident, head, form_guard, escape(proposal.subject), say("UI-COLUMNS-CHOICE"), options, say("UI-COLUMNS-WORDS"),
                escape(", ".join(entry["words"])), say("UI-COLUMNS-WORDS-HELP"), say("UI-COLUMNS-NAME"),
                escape(proposal.name), dates, say("UI-COLUMNS-SAVE"))


def _unescaped(text: str) -> str:
    from html import unescape

    return unescape(text)


def _plain(say: Callable[..., str], key: str) -> str:
    """A catalogue text for use inside another one (which escapes it again)."""
    from html import unescape

    return unescape(say(key))
