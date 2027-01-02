"""The "How your tables belong together" part of the Confirm data page: one line per link with the one state the answers use.

Pure HTML from `app_main.AdminKnowledge.links()`: names, states and shares only, never a value. Plain forms, no script. Open on
the page: "Please decide" (only links that need a person). Folded with their number, and by table: "Probably right" (part of
the page's one button), "In use", and "Unlikely" (values only, not usable, rejected). All texts are catalogue ids."""

from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping

from autorag.engine import generated_measures as gm

_STATE_KEYS = {"confirmed": "UI-LINKS-STATE-confirmed", "unconfirmed": "UI-LINKS-STATE-unconfirmed",
               "waiting": "UI-LINKS-STATE-waiting", "rejected": "UI-LINKS-STATE-rejected"}


def words(table: str) -> str:
    return gm.spoken(table.split(".")[-1])


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _end(table: str, column: str, say: Callable[..., str]) -> str:
    return escape(f"{table}.{column}") if column else say("UI-LINKS-HIDDEN-COLUMN", table=table)


def line(row: Mapping[str, Any], say: Callable[..., str], t: Callable[..., str]) -> str:
    child = row.get("child_one") or words(row["child"])
    parent = row.get("parent_one") or words(row["parent"])
    said = escape(_sentence(t("UI-LINKS-BELONG", child=child, parent=parent)))
    return "<strong>{}</strong>: {} &rarr; {}".format(said, _end(row["child"], row["child_column"], say),
                                                     _end(row["parent"], row["parent_column"], say))


def _item(row: Mapping[str, Any], say: Callable[..., str], t: Callable[..., str], guard: str, generation: int) -> str:
    share = ""
    if row["percent"] is not None:
        share = " " + say("UI-LINKS-SHARE", percent=row["percent"])
    buttons = []
    if row["state"] == "waiting":  # an unlikely one is no question: it stands in its fold, and can still be switched on there
        buttons = (["accept"] if row["can_accept"] else []) + ["reject"]
    elif row.get("proven"):  # count31: in use because the data proves it; the admin can still say no
        buttons = ["reject"]
    elif row["state"] == "unconfirmed":  # found by the search: the app's own figures wait for a yes; else it can be switched off
        buttons = (["accept"] if row["can_accept"] else []) + ["reject"]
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
    if row.get("waiting"):
        share += " <strong>{}</strong>".format(say("UI-DRAFT-MARK"))
    return '<li data-state="{}" data-reference="{}"><p>{}</p><p class="muted">{}: {}{}</p><div class="button-row">{}</div></li>'.format(
        row["state"], escape(row["reference"]), line(row, say, t), say(_STATE_KEYS[row["state"]]),
        say("UI-LINKS-WHY-" + row["why"]), share, forms)


def _fold(title: str, inner: str) -> str:
    return '<details class="group"><summary>{}</summary>{}</details>'.format(title, inner) if inner else ""


def _by_table(rows: list[Mapping[str, Any]], item: Callable[..., str], say: Callable[..., str]) -> str:
    """Links folded once more by the table that points, each fold with its number."""
    tables: dict[str, list[str]] = {}
    for row in rows:
        tables.setdefault(row["child"], []).append(item(row))
    return "".join('<details><summary>{}</summary><ul>{}</ul></details>'.format(
        say("UI-LINKS-OF-TABLE", table=words(table), count=len(items)), "".join(items))
        for table, items in tables.items())


def _capped(items: list[str], show: int, say: Callable[..., str]) -> str:
    """The first `show` open; the rest behind one click, with their number."""
    rest = items[show:]
    more = "<details><summary>{}</summary><ul>{}</ul></details>".format(
        say("UI-SHOW-MORE", count=len(rest)), "".join(rest)) if rest else ""
    return "<ul>{}</ul>{}".format("".join(items[:show]), more)


def _way_label(path: list[Mapping[str, str]], say: Callable[..., str]) -> str:
    between = ", ".join(words(step["parent"]) for step in path[:-1])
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
    question = escape(_sentence(t("UI-LINKS-WAY-QUESTION", start=way.get("start_one") or words(way["start"]),
                                goal=way.get("goal_one") or words(way["goal"]))))
    mark = " <strong>{}</strong>".format(say("UI-DRAFT-MARK")) if way.get("waiting") else ""
    return ('<li data-way="{}">{}<form method="post" action="/admin/data/way">{}<input type="hidden" name="subject" value="{}">'
            '<input type="hidden" name="generation" value="{}"><label for="{}">{}</label><div class="button-row"><select id="{}" name="choice">{}</select>'
            '<button type="submit">{}</button></div></form></li>').format(
                escape(way["subject"]), mark, guard, escape(way["subject"]), generation, ident, question, ident, options,
                say("UI-LINKS-WAY-SAVE"))


def links_section(data: Mapping[str, Any], t: Callable[..., str], form_guard: str, show: int) -> str:
    """`t` = catalogue text (not escaped). `form_guard`: the hidden anti-forgery field every form carries. `show`: how many
    questions stand open before the rest is folded."""
    say = lambda key, **values: escape(t(key, **values))  # noqa: E731
    heading = "<h2 id=\"links\">{}</h2>".format(say("UI-LINKS-HEADING"))
    rows, ways, generation = data["links"], data["ways"], data["generation"]
    if not rows:
        return heading + "<p>{}</p>".format(say("UI-LINKS-NOTHING"))
    item = lambda row: _item(row, say, t, form_guard, generation)  # noqa: E731
    proven = [r for r in rows if r.get("proven")]  # they stand in their own list and in no other
    rows = [r for r in rows if not r.get("proven")]
    waiting = [r for r in rows if r["state"] == "waiting"]
    found = [r for r in rows if r["state"] == "unconfirmed" and r["can_accept"] and not r["weak"]]  # no figure goes over it before a yes
    clear = [r for r in rows if r["listed"]]  # named in the recommendation above, accepted by its button
    decide = [item(r) for r in waiting if r["can_accept"] and not r["listed"] and not r["weak"]]
    decide += [item(r) for r in found if not r["listed"]]
    in_use = [r for r in rows if r["state"] == "confirmed" or r["state"] == "unconfirmed" and not r["weak"] and r not in found]
    unlikely = [r for r in waiting if not r["listed"] and (r["weak"] or not r["can_accept"])]
    unlikely += [r for r in rows if r["state"] == "rejected" or r["state"] == "unconfirmed" and r["weak"]]
    out = [heading, "<p>{}</p>".format(say("UI-LINKS-HELP"))]
    if proven:
        out.append('<h3 class="proven">{}</h3>{}'.format(say("UI-LINKS-PROVEN", count=len(proven)),  # not "<h3>": nothing is asked here
                                          _capped([item(r) for r in proven], show, say)))
    if decide:
        out.append("<h3>{}</h3>{}".format(say("UI-LINKS-DECIDE", count=len(decide)), _capped(decide, show, say)))
    if ways:
        out.append("<h3>{}</h3>{}".format(say("UI-LINKS-WAYS", count=len(ways)), _capped(
            [_way(n, way, say, t, form_guard, generation) for n, way in enumerate(ways, 1)], show, say)))
    out.append(_fold(say("UI-LINKS-PROBABLE", count=len(clear)), _by_table(clear, item, say)))
    out.append(_fold(say("UI-LINKS-IN-USE", count=len(in_use)), _by_table(in_use, item, say)))
    out.append(_fold(say("UI-LINKS-UNLIKELY", count=len(unlikely)), _by_table(unlikely, item, say)))
    return "".join(out)


def _spans(spans: Any, t: Callable[..., str]) -> str:
    return ", ".join("{} – {}".format(first, last) for first, last in spans) if spans else ""


def _months(months: Any) -> list[dict[str, Any]]:
    """Months in a row that hold the same are one line."""
    lines: list[dict[str, Any]] = []
    for month in months:
        same = {key: month.get(key) for key in ("there", "source", "factor", "codes", "by", "at")}
        span = month.get("span") or []
        label = span[0][:7] if span else ""
        if lines and lines[-1]["same"] == same:
            lines[-1]["last"] = label
        else:
            lines.append({"same": same, "first": label, "last": label})
    return lines


def finished_layer_section(data: Mapping[str, Any], t: Callable[..., str]) -> str:
    """The published joined table as engine/finished_layer.py describes it: every column with its months, names in the
    sources, unit, conversion, codes and who confirmed; what is open and blocks; private columns by name only."""
    def safe(value: Any) -> str:
        return escape(str(value), quote=True)

    def say(key: str, **values: Any) -> str:
        return safe(t(key, **values))

    def blocked(items: Any) -> str:
        return "".join("<li>{}{}</li>".format(safe(item["reason"]),
                                              " <span class=\"muted\">({})</span>".format(safe(_spans([item["span"]], t)))
                                              if item.get("span") else "") for item in items)

    def column(entry: Mapping[str, Any], opened: bool = False) -> str:
        rows = []
        for line in _months(entry.get("months", ())):
            same = line["same"]
            when = line["first"] if line["first"] == line["last"] else "{} – {}".format(line["first"], line["last"])
            if not same["there"]:
                rows.append("<tr><td>{}</td><td colspan=\"4\" class=\"muted\">{}</td></tr>".format(
                    safe(when), say("BUILD-M-NOT-THERE")))
                continue
            conversion = (say("BUILD-M-AS-IS") if str(same["factor"]) == "1"
                          else say("BUILD-M-TIMES", factor=same["factor"]))
            codes = "".join("<div>{} = {}</div>".format(safe(written), safe(meant)) for written, meant in same["codes"] or ())
            who = (say("BUILD-M-CONFIRMED", by=same["by"], at=same["at"]) if same["by"]
                   else say("BUILD-M-NOT-CONFIRMED"))
            rows.append("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                safe(when), safe(same["source"]), conversion, codes or "–", who))
        head = "".join("<th>{}</th>".format(say(key)) for key in (
            "BUILD-M-COL-MONTHS", "BUILD-M-COL-NAME", "BUILD-M-COL-CONVERSION", "BUILD-M-COL-CODES",
            "BUILD-M-COL-CONFIRMED"))
        about = [safe(entry.get("meaning") or "")]
        if entry.get("unit"):
            about.append(say("BUILD-M-UNIT", unit=entry["unit"]))
        about.append(say("BUILD-M-PERIOD", period=_spans(entry["usable"], t)) if entry.get("usable")
                     else say("BUILD-M-NO-PERIOD"))
        open_items = entry.get("open") or ()
        search_text = " ".join([str(entry.get("name", "")), *(str(month.get("source", ""))
                                                                  for month in entry.get("months", ()))])
        return ("<details class=\"layer-column\" data-column=\"{name}\" data-search=\"{search}\"{opened}><summary><strong>{name}</strong>{count}</summary>"
                "<p>{about}</p>{blocked}<div class=\"table-scroll\"><table><thead><tr>{head}</tr></thead>"
                "<tbody>{rows}</tbody></table></div></details>").format(
                    name=safe(entry.get("name", "")), search=safe(search_text), opened=" open" if opened else "",
                    count=" <span class=\"mark problem\">{}</span>".format(len(open_items)) if open_items else "",
                    about=" · ".join(part for part in about if part), head=head, rows="".join(rows),
                    blocked="<ul class=\"warn\">{}</ul>".format(blocked(open_items)) if open_items else "")

    columns = list(data.get("columns", ()))
    waiting = [entry for entry in columns if entry.get("open")]
    ready = [entry for entry in columns if not entry.get("open")]
    private = list(data.get("private", ()))
    out = ["<section class=\"finished-layer\" data-column-count=\"{}\">".format(len(columns)),
           "<h1>{}</h1><h2>{}</h2>".format(say("BUILD-M-TITLE"), safe(data.get("title", ""))),
           "<p>{}</p>".format(say("BUILD-M-PERIOD", period=_spans(data["period"], t)) if data.get("period")
                              else say("BUILD-M-NO-PERIOD")),
           "<p>{}</p>".format(say("BUILD-M-SUMMARY", ready=len(ready), open=len(waiting), private=len(private)))]
    if data.get("blocks"):
        out.append("<div class=\"notice\"><strong>{}</strong><ul>{}</ul></div>".format(
            say("BUILD-M-BLOCKS"), blocked(data["blocks"])))
    if not columns:
        out.append("<p>{}</p>".format(say("BUILD-M-NO-COLUMNS")))
    if columns:  # the search box appears only with the script that answers it
        out.append('<div class="layer-search-box" hidden><label class="layer-search-label" for="finished-layer-search">'
                   '{}</label><input id="finished-layer-search" class="layer-search" type="search" autocomplete="off">'
                   '</div>'.format(say("BUILD-M-SEARCH")))
    if data.get("state_cases"):  # a list of states that is not proven: the question to the administrator
        out.append("<p class=\"notice\">{}</p>".format(
            say("BUILD-M-STATE-TWICE", table=data.get("title", ""), count=data["state_cases"]) if data["state_cases"] > 0
            else say("BUILD-M-STATE-NO-THING", table=data.get("title", ""))))
    if waiting:  # never inside a closed list; the first one shows at once what is to do
        out.append('<h2 class="layer-attention">{} ({})</h2>'.format(say("BUILD-M-ATTENTION"), len(waiting)))
        out.extend(column(entry, place == 0) for place, entry in enumerate(waiting))
    if ready:
        out.append('<details class="layer-table" data-table="{}" open data-close><summary>{}</summary>'.format(
            safe(data.get("title", "")), say("BUILD-M-TABLE-COLUMNS", name=data.get("title", ""), count=len(ready))))
        out.extend(column(entry) for entry in ready)
        out.append("</details>")
    for table, lists in data.get("many_to_many", ()):
        out.append("<p class=\"notice\">{}</p>".format(say("BUILD-M-MANY", table=table, lists=", ".join(lists))))
    if private:
        out.append("<h2>{}</h2><p>{}</p><ul>{}</ul>".format(say("BUILD-M-PRIVATE-TITLE"), say("BUILD-M-PRIVATE"),
                                                           "".join("<li>{}</li>".format(safe(name)) for name in private)))
    out.append("<p><a class=\"button-link\" href=\"/admin/sources\">{}</a></p>"
               "<script src=\"/static/lists.js\" defer></script></section>".format(say("BUILD-M-AGAIN")))
    return "".join(out)
