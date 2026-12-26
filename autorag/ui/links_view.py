"""The "How your tables belong together" part of the Confirm data page: one line per link with the one state the answers use.

Pure HTML from `app_main.AdminKnowledge.links()`: names, states and shares only, never a value. Plain forms, no script. Links that
wait and are doubtful come first; the clear ones and those that need no decision are folded with their number, but are in the
page. All texts are catalogue ids."""

from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping

from autorag.engine import generated_measures as gm

_STATE_KEYS = {"confirmed": "UI-LINKS-STATE-confirmed", "unconfirmed": "UI-LINKS-STATE-unconfirmed",
               "waiting": "UI-LINKS-STATE-waiting", "rejected": "UI-LINKS-STATE-rejected"}


def _words(table: str) -> str:
    return gm.spoken(table.split(".")[-1])


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _end(table: str, column: str, say: Callable[..., str]) -> str:
    return escape(f"{table}.{column}") if column else say("UI-LINKS-HIDDEN-COLUMN", table=table)


def _line(row: Mapping[str, Any], say: Callable[..., str], t: Callable[..., str]) -> str:
    child, parent = _words(row["child"]), _words(row["parent"])
    words = escape(_sentence(t("UI-LINKS-BELONG", child=child, parent=parent)))
    return "<strong>{}</strong>: {} &rarr; {}".format(words, _end(row["child"], row["child_column"], say),
                                                     _end(row["parent"], row["parent_column"], say))


def _item(row: Mapping[str, Any], say: Callable[..., str], t: Callable[..., str], guard: str, generation: int) -> str:
    share = ""
    if row["percent"] is not None:
        share = " " + say("UI-LINKS-SHARE", percent=row["percent"])
    buttons = []
    if row["state"] == "waiting":  # nothing to ask where the link is simply not used: it cannot be, or only values overlap
        buttons = ["accept", "reject"] if row["can_accept"] and not row["weak"] else []
    elif row["state"] == "unconfirmed" and row["can_accept"]:  # found by the search: the app's own figures wait for a yes
        buttons = ["accept", "reject"]
    elif row["state"] == "confirmed":
        buttons = ["reject"]
    elif row["state"] == "rejected":
        buttons = ["accept"]
    forms = "".join(
        '<form method="post" action="/admin/data/link">{}<input type="hidden" name="reference" value="{}">'
        '<input type="hidden" name="generation" value="{}"><input type="hidden" name="choice" value="{}">'
        '<button type="submit">{}</button></form>'.format(guard, escape(row["reference"]), generation, choice,
                                                          say("UI-LINKS-YES" if choice == "accept" else "UI-LINKS-NO"))
        for choice in buttons)
    return '<li data-state="{}" data-reference="{}"><p>{}</p><p class="muted">{}: {}{}</p>{}</li>'.format(
        row["state"], escape(row["reference"]), _line(row, say, t), say(_STATE_KEYS[row["state"]]),
        say("UI-LINKS-WHY-" + row["why"]), share, forms)


def _fold(title: str, items: list[str]) -> str:
    return "<details><summary>{}</summary><ul>{}</ul></details>".format(title, "".join(items)) if items else ""


def _way_label(path: list[Mapping[str, str]], say: Callable[..., str]) -> str:
    between = ", ".join(_words(step["parent"]) for step in path[:-1])
    first = path[0]
    column = f"{first['child']}.{first['child_column']}" if first["child_column"] else first["child"]
    if between:
        return say("UI-LINKS-WAY-THROUGH", tables=between, column=column)
    return say("UI-LINKS-WAY-DIRECT", column=column)


def _way(number: int, way: Mapping[str, Any], say: Callable[..., str], t: Callable[..., str], guard: str, generation: int) -> str:
    ident = "way-{}".format(number)
    options = '<option value="">{}</option>'.format(say("UI-LINKS-WAY-NONE")) + "".join(
        '<option value="{}"{}>{}</option>'.format(escape(o["key"]), " selected" if o["key"] == way["chosen"] else "",
                                                  _way_label(o["path"], say)) for o in way["options"])
    question = escape(_sentence(t("UI-LINKS-WAY-QUESTION", start=_words(way["start"]), goal=_words(way["goal"]))))
    return ('<li data-way="{}"><form method="post" action="/admin/data/way">{}<input type="hidden" name="subject" value="{}">'
            '<input type="hidden" name="generation" value="{}"><label for="{}">{}</label><select id="{}" name="choice">{}</select>'
            '<button type="submit">{}</button></form></li>').format(
                escape(way["subject"]), guard, escape(way["subject"]), generation, ident, question, ident, options,
                say("UI-LINKS-WAY-SAVE"))


def links_section(data: Mapping[str, Any], t: Callable[..., str], form_guard: str) -> str:
    """`t` = catalogue text (not escaped). `form_guard`: the hidden anti-forgery field every form carries."""
    say = lambda key, **values: escape(t(key, **values))  # noqa: E731
    heading = "<h2 id=\"links\">{}</h2>".format(say("UI-LINKS-HEADING"))
    rows, ways, generation = data["links"], data["ways"], data["generation"]
    if not rows:
        return heading + "<p>{}</p>".format(say("UI-LINKS-NOTHING"))
    item = lambda row: _item(row, say, t, form_guard, generation)  # noqa: E731
    waiting = [r for r in rows if r["state"] == "waiting"]
    doubtful = [item(r) for r in waiting if r["can_accept"] and not r["clear"] and not r["weak"]]
    weak = [item(r) for r in waiting if r["can_accept"] and r["weak"]]
    clear = [item(r) for r in waiting if r["clear"]]
    unusable = [item(r) for r in waiting if not r["can_accept"]]
    found = [r for r in rows if r["state"] == "unconfirmed" and r["can_accept"]]
    doubtful += [item(r) for r in found]
    done = [item(r) for r in rows if r["state"] in ("confirmed", "unconfirmed") and r not in found]
    rejected = [item(r) for r in rows if r["state"] == "rejected"]
    out = [heading, "<p>{}</p>".format(say("UI-LINKS-HELP"))]
    if clear:
        out.append('<form method="post" action="/admin/data/recommended">{}<button type="submit">{}</button></form>'
                   '<p class="muted">{}</p>'.format(form_guard, say("UI-COLUMNS-ALL"), say("UI-COLUMNS-ALL-HELP")))
    if doubtful:
        out.append("<h3>{}</h3><ul>{}</ul>".format(say("UI-LINKS-DECIDE", count=len(doubtful)), "".join(doubtful)))
    if ways:
        out.append("<h3>{}</h3><ul>{}</ul>".format(say("UI-LINKS-WAYS", count=len(ways)), "".join(
            _way(n, way, say, t, form_guard, generation) for n, way in enumerate(ways, 1))))
    out.append(_fold(say("UI-LINKS-CLEAR", count=len(clear)), clear))
    if rejected:
        out.append("<h3>{}</h3><ul>{}</ul>".format(say("UI-LINKS-REJECTED", count=len(rejected)), "".join(rejected)))
    out.append(_fold(say("UI-LINKS-WEAK", count=len(weak)), weak))
    out.append(_fold(say("UI-LINKS-IN-USE", count=len(done)), done))
    out.append(_fold(say("UI-LINKS-UNUSABLE", count=len(unusable)), unusable))
    return "".join(out)
