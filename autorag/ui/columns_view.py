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
    if choice.startswith(gm.OF):
        return say("UI-COLUMNS-CHOICE-of", column=choice[len(gm.OF):])
    return say(choice_key(choice, type_key, proposal_kind))


def offered(proposal: Any) -> list[str]:
    """The choices a page shows for one column, "Keep hidden" last."""
    return [c for c in proposal.allowed if c.startswith(gm.OF)] + [
        c for c in (gm.SUM, gm.AVG, gm.LAST, gm.EACH, gm.USE) if c in proposal.allowed] + [gm.HIDDEN]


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


# ---- "Your business figures": one list the admin ticks or crosses (business_figures) ---------------------------------

_TICK, _CROSS = "&#10003;", "&#10007;"


def _button(action: str, guard: str, fields: Mapping[str, str], mark: str, text: str, quiet: bool = True,
            inner: str = "", about: str = "") -> str:
    """One form of one button. With `about` only the sign is shown; the words and the name stand in its label."""
    hidden = "".join('<input type="hidden" name="{}" value="{}">'.format(escape(k), escape(v)) for k, v in fields.items())
    label = ' title="{0}" aria-label="{0}: {1}"'.format(text, about) if about else ""
    shown = mark if about else "{} {}".format(mark, text) if mark else text
    return '<form method="post" action="/admin/data/figures/{}">{}{}{}<button type="submit" class="{}"{}>{}</button></form>'.format(
        action, guard, hidden, inner, "secondary" if quiet else "source-primary", label, shown)


def _options(choices: Any, chosen: str) -> str:
    return "".join('<option value="{}"{}>{}</option>'.format(
        escape(value), " selected" if value == chosen else "", escape(label)) for value, label in choices)


def _note(row: Mapping[str, Any], say: Callable[..., str]) -> tuple[str, str]:
    """(how the row stands, the one line that says what the app does not know)."""
    if row["blocked"]:
        return "blocked", "{} {}".format(escape(row["blocked"]), say("BF-BLOCKED-DO"))
    if row["extra"] and row["state"] == "waiting":
        return ("asked" if row["question"] else "sure"), say("BF-SELDOM-WHY")
    return ("asked", escape(row["question"])) if row["question"] else ("sure", "")


def _figure(row: Mapping[str, Any], say: Callable[..., str], plain: Callable[..., str], guard: str) -> str:
    """One short row; everything else opens below it."""
    ident = {"ident": row["id"], "shown": row["shown"]}
    about = escape(row["name"])
    standing, note = _note(row, say)
    month = say("BF-EXAMPLE-MONTH", month=row["month"]) if row["month"] else say("BF-EXAMPLE-ALL")
    value = '<span class="bf-value">{} <span class="muted">{}</span></span>'.format(escape(row["value"]), month) \
        if row["value"] else ""
    summary = ('<h3>{}</h3>{}<span class="bf-facts"><span class="bf-how">{}</span><span class="bf-unit">{}</span>'
               '<span class="bf-date">{}</span></span>{}').format(
        about, value, escape(row["calculation"]), escape(row["unit"]), escape(row["date"]) or say("BF-DATE-NONE"),
        '<span class="bf-note">{}</span>'.format(note) if note else "")
    facts = [(say("BF-SPLIT"), escape(", ".join(row["splits"])) or say("BF-SPLIT-NONE")),
             (say("BF-SOURCE"), escape(row["source"]))]
    more = '<p class="bf-meaning">{}</p><dl>{}</dl>{}'.format(
        escape(row["meaning"]), "".join("<dt>{}</dt><dd>{}</dd>".format(k, v) for k, v in facts),
        _change(row, say, plain, guard))
    pick = ""
    if row["question"] and len(row["dates"]) > 1 and not row["blocked"] and row["state"] != "approved":
        pick = '<select name="date" aria-label="{}: {}">{}</select>'.format(say("BF-DATE"), about, _options(
            [*([] if row["date_column"] else [("", plain("BF-DATE-CHOOSE"))]), *row["dates"]], row["date_column"]))
    marks = ""
    if row["state"] != "approved" and not row["blocked"]:
        marks += _button("decide", guard, {**ident, "state": "approved"}, _TICK, say("BF-TICK"), True, pick, about)
    if row["state"] != "closed":
        marks += _button("decide", guard, {**ident, "state": "closed"}, _CROSS, say("BF-CROSS"), True, "", about)
    else:
        marks += _button("decide", guard, {**ident, "state": "waiting"}, "", say("BF-BACK"))
    return ('<article class="bf-row" id="{}" data-standing="{}"><details><summary>{}</summary>{}</details>'
            '<div class="bf-marks">{}</div></article>').format(escape(row["id"]), standing, summary, more, marks)


def _change(row: Mapping[str, Any], say: Callable[..., str], plain: Callable[..., str], guard: str) -> str:
    """The opened line: name, meaning, and what is done with each column."""
    if not row["columns"]:
        return ""
    ident = escape(row["id"])

    def field(name: str, label: str, value: str) -> str:
        return '<label for="{0}-{1}">{2}</label><input id="{0}-{1}" name="{1}" type="text" value="{3}">'.format(
            ident, name, label, escape(value))

    def pick(name: str, label: str, choices: Any, chosen: str) -> str:
        return '<label for="{0}-{1}">{2}</label><select id="{0}-{1}" name="{1}">{3}</select>'.format(
            ident, escape(name), label, _options(choices, chosen))

    parts = "".join(pick("part:" + column, escape(label),
                         [(p, plain("BF-PART-" + p.upper())) for p in ("none", "add", "subtract", "over", "less")], part)
                    for column, label, part in row["columns"])
    body = (field("name", say("BF-NAME"), row["name"]) + field("meaning", say("BF-MEANING"), row["meaning"])
            + pick("kind", say("BF-KIND"), [(k, plain("BF-KIND-" + k.upper())) for k in row["kinds"]], row["kind"])
            + pick("unit", say("BF-UNIT"), [(u, plain("BF-UNIT-" + u.upper())) for u in row["units"]], row["unit_id"])
            + pick("date", say("BF-DATE"), [("", plain("BF-DATE-NONE")), *row["dates"]], row["date_column"])
            + "<fieldset><legend>{}</legend>{}</fieldset>".format(say("BF-PARTS"), parts)
            + pick("leave_column", say("BF-LEAVE-COLUMN"),
                   [("", plain("BF-LEAVE-NONE")), *((c, label) for c, label, _ in row["columns"])], row["leave"][0])
            + field("leave_value", say("BF-LEAVE-VALUE"), row["leave"][1]))
    return '<details class="bf-change"><summary>{}</summary>{}</details>'.format(say("BF-OPEN"), _button(
        "change", guard, {"ident": row["id"], "shown": row["shown"]}, "", say("BF-SAVE"), True, body))


def figures_section(view: Mapping[str, Any], t: Callable[..., str], guard: str) -> str:
    """"Please decide", then what the app is sure of, then the rest folded. Exactly one red button: tick all, and once
    nothing is left for it the way to the next step."""
    say = lambda key, **values: escape(t(key, **values))  # noqa: E731
    out = ['<section id="figures"><h2>{}</h2><p>{}</p>'.format(say("BF-HEADING"), say("BF-HELP"))]
    if view["state"] == "running":
        out.append('<meta http-equiv="refresh" content="{}"><p class="notice" role="status">{}</p>'.format(
            int(view["refresh"]), say("BF-RUNNING", done=view["done"], total=view["total"])))
        return "".join(out) + "</section>"
    if view["state"] in ("failed", "partly"):
        out.append('<p class="notice" role="status">{}</p>'.format(say("BF-" + view["state"].upper())))
    rows = view["rows"]
    open_ = [r for r in rows if r["state"] == "waiting" and not r["blocked"] and not r["extra"]]
    unsure = [r for r in open_ if r["question"] or r["alone"]]
    sure = [r for r in open_ if r not in unsure]
    whole = [r for r in open_ if not r["alone"]]
    if whole:
        fields = {"i:" + r["id"]: r["shown"] for r in whole}
        out.append('<div class="button-row">{}{}</div>'.format(
            _button("all", guard, {**fields, "state": "approved"}, _TICK, say("BF-TICK-ALL", n=len(whole)), False),
            _button("all", guard, {**fields, "state": "closed"}, _CROSS, say("BF-CROSS-ALL", n=len(whole)))))
    for key, found in (("BF-UNSURE", unsure), ("BF-READY", sure)):
        if found:
            out.append("<h3>{}</h3>".format(say(key, n=len(found))))
            out += [_figure(r, say, t, guard) for r in found]
    waiting = [r for r in rows if r["state"] == "waiting"]
    for key, found, mark in (("BF-EXTRA", [r for r in waiting if r["extra"] and not r["blocked"]], ' class="bf-extra"'),
                             ("BF-CONFIRMED", [r for r in rows if r["state"] == "approved"], ' class="bf-confirmed"'),
                             ("BF-BLOCKED", [r for r in waiting if r["blocked"]], ""),
                             ("BF-CLOSED", [r for r in rows if r["state"] == "closed"], "")):
        if found:
            out.append("<details{}><summary>{}</summary>{}</details>".format(
                mark, say(key, n=len(found)), "".join(_figure(r, say, t, guard) for r in found)))
    if not rows:
        out.append("<p>{}</p>".format(say("BF-NONE")))
    out.append('<p><a class="button-link{}" href="/admin/users">{}</a></p>'.format(
        " secondary" if whole else " source-primary", say("BF-NEXT")))
    return "".join(out) + "</section>"
