"""run-layer L4: the HTML of "This is what I understood". Pure text from what `understood_pages.collect` read; names and words
only, never a stored value. Plain forms (no script); everything typed or read is escaped; all texts are catalogue ids."""

from __future__ import annotations

from html import escape
from typing import Any, Callable, Mapping
from urllib.parse import quote

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_layer as kl
from autorag.engine import layer_changes as lc
from autorag.ui import columns_view

_NUMBER_ROLES = (gm.R_AMOUNT, gm.R_PRICE, gm.R_QUANTITY, gm.R_SCORE, gm.R_STOCK)


def said(origin: str, text: str) -> str:
    """A sentence somebody said (database, AI, admin); one the app only made from the name is not shown as a meaning."""
    return text.strip() if origin not in ("", kl.CODE) else ""


def everyday(entry: Any) -> list[tuple[str, str, str]]:
    """The names to show: not the rejected ones, and not the singular and plural forms the app made of a table's name."""
    return [n for n in entry.names if n[2] != kl.REJECTED and not (entry.kind == gm.TABLE and n[1] == kl.CODE)]


def words(entry: Any) -> list[str]:
    return [w for w, _, _ in everyday(entry)]


def may_accept(state: Any) -> bool:
    """A link the answers already use but nobody confirmed, or one the answer model lets a Yes put in use."""
    return bool(state.can_accept) or state.state == am.L_UNCONFIRMED


def page(data: Mapping[str, Any] | None, t: Callable[..., str], csrf: str, *, open_id: str = "", saved: bool = False,
         learn: bool = False, newer: bool = False, took: bool = False) -> str:
    say = lambda key, **values: escape(t(key, **values))  # noqa: E731
    head = '<link rel="stylesheet" href="/static/understood.css"><h1>{}</h1>'.format(say("UI-UNDERSTOOD-TITLE"))
    if data is None:
        return head + "<p>{}</p>".format(say("UI-UNDERSTOOD-NONE"))
    hidden = '<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="generation" value="{}">'.format(
        escape(csrf), escape(str(data["generation"])))
    view = _View(data, say, hidden, open_id, csrf)
    out = [head, '<p><a href="/admin/understood?open=help#help">{}</a></p>'.format(say("UI-UNDERSTOOD-HELP-LINK"))]
    if saved:
        out.append('<p class="notice" role="status">{}</p>'.format(say("UI-UNDERSTOOD-TAKEN" if took else "UI-UNDERSTOOD-SAVED")))
    out.append('<p><strong>{}</strong> {}</p>'.format(
        say("UI-UNDERSTOOD-FOUND", **{kind: t("UI-UNDERSTOOD-N-{}{}".format(kind, "-one" if number == 1 else ""), number=number)
                                      for kind, number in (("tables", len(data["tables"])), ("links", data["links"]),
                                                           ("figures", data["figures"]))}),
        say("UI-UNDERSTOOD-SURE", sure=data["sure"], doubts=len(data["doubts"]))))
    if newer:
        out.append('<p class="notice" role="status">{}</p>'.format(say("UI-UNDERSTOOD-NEWER")))
    if data["waiting"]:
        one = "-ONE" if data["waiting"] == 1 else ""
        out.append('<p class="muted">{}</p>'.format(say("UI-UNDERSTOOD-WAITING" + one, number=data["waiting"])))
    if data.get("rules_only"):
        out.append('<p class="notice" role="status">{}</p>'.format(say("UI-UNDERSTOOD-RULES-ONLY")))
    out.append(view.finds())
    out.append(view.suggested())
    meanings = data.get("meanings")
    if meanings and meanings["done"] and meanings.get("state") in (None, "done", "no_model"):
        out.append('<p class="muted">{}</p>'.format(escape(meanings["text"])))
    if meanings and meanings.get("state") in ("running", "waiting", "paused"):
        out.append('<div class="u-learn notice" role="status"><span>{}</span> '.format(escape(meanings["text"])))
        buttons = [("/learn", "UI-UNDERSTOOD-LEARN")]
        if meanings["state"] != "paused":
            buttons.append(("/pause", "UI-UNDERSTOOD-PAUSE"))
        out.extend('<form method="post" action="/admin/understood{}">{}<button type="submit">{}</button></form>'.format(
            path, hidden, say(label)) for path, label in buttons)
        out.append('</div>')
    elif not data["learned"] and (meanings or {}).get("state") != "done":
        out.append('<form class="u-learn notice" method="post" action="/admin/understood/learn">{}<span>{}</span> '
                   '<button type="submit">{}</button></form>'.format(
                       hidden, say("UI-UNDERSTOOD-NOT-LEARNED"), say("UI-UNDERSTOOD-LEARN")))
    if learn:
        out.append('<p class="notice" role="status">{}</p>'.format(say("UI-UNDERSTOOD-LEARN-LATER")))
    out.append(view.new_since())
    out.append(view.doubts())
    out.append(view.unlikely())
    out.append(view.taken())
    out.append(view.pairs())
    out.append(view.cards())
    out.append(view.documents())
    out.append('<p><a href="/admin/data">{}</a></p><details id="help"{}><summary>{}</summary><p>{}</p></details>'.format(
        say("UI-UNDERSTOOD-OTHER"), " open" if open_id == "help" else "", say("UI-UNDERSTOOD-HELP-LINK"),
        say("UI-UNDERSTOOD-HELP")))
    return "".join(out)


class _View:
    def __init__(self, data: Mapping[str, Any], say: Callable[..., str], hidden: str, open_id: str, csrf: str = "") -> None:
        self.data, self.say, self.hidden, self.open_id, self.csrf = data, say, hidden, open_id, csrf
        self.entries = data["entries"]
        self.tables = {e.table: e for e in data["tables"]}

    # ---------------------------------------------------------------------------------------------- small parts

    def tag(self, origin: str, state: str) -> str:
        return ' <span class="u-tag u-{1}" data-origin="{0}" data-state="{1}">{2}, {3}</span>'.format(
            escape(origin), escape(state), self.say("UI-UNDERSTOOD-ORIGIN-" + origin), self.say("UI-UNDERSTOOD-STATE-" + state))

    def plain(self, entry: Any) -> str:
        """The name shown: the admin's own word; for a stored name with a short form ("tax amt") the learned everyday
        name, else the form written out. The stored name stays in the folds."""
        own = next((w for w, origin, state in entry.names if origin == kl.ADMIN and state == kl.CONFIRMED), "")
        stored = gm.spoken(entry.column) if entry.kind == gm.COLUMN else entry.name
        written = self.data["readable"](stored)
        if not own and written != stored:
            own = next((w for w, origin, state in entry.names
                        if origin in (kl.AI, kl.LEARNED) and state != kl.REJECTED), "")
        return own or written

    def name(self, entry: Any) -> str:
        return escape(self.plain(entry))

    def shown_table(self, table: str) -> str:
        """The admin's own name; else, for a name of several database words, a learned two-word name that shares one."""
        stored = gm.spoken(table.split(".")[-1])
        entry = self.tables.get(table)
        names = entry.names if entry is not None else ()
        own = next((w for w, origin, state in names if origin == kl.ADMIN and state == kl.CONFIRMED
                    and w.casefold() != stored.casefold()), "")
        held = set(stored.casefold().split())
        if not own and len(held) > 1:
            own = next((w for w, origin, state in names if origin in (kl.AI, kl.LEARNED) and state != kl.REJECTED
                        and len(w.split()) == 2 and held & set(w.casefold().split())), "")
        return own or self.data["readable"](stored)

    def table_name(self, table: str) -> str:
        return escape(self.shown_table(table))

    def row_of(self, table: str) -> str:
        entry = self.tables.get(table)
        if entry is None or not entry.row:
            return self.shown_table(table)
        shown = self.shown_table(table)
        if entry.row_from in ("", kl.CODE) and shown.casefold() != gm.spoken(table.split(".")[-1]).casefold():
            return self.data["one"](shown)
        return self.one(entry)

    def one(self, table: Any) -> str:
        """What one row is called: somebody's own word as said; the app's own word in the singular."""
        return self.data["one"](table.row) if table.row_from in ("", kl.CODE) else table.row

    def names(self, entry: Any) -> str:
        """The everyday names, those of one origin and state under one mark."""
        groups: dict[tuple[str, str], list[str]] = {}
        own = gm.spoken(entry.column if entry.kind == gm.COLUMN else entry.table.split(".")[-1]).casefold()
        for word, origin, state in everyday(entry):
            if word.casefold() != own or origin in (kl.AI, kl.LEARNED):  # its own name again says nothing
                groups.setdefault((origin, state), []).append(escape(word))
        return "; ".join(", ".join(found) + self.tag(*key) for key, found in groups.items())

    def meaning(self, entry: Any) -> str:
        text = said(entry.meaning_from, entry.meaning)
        if not text:
            return ""
        state = {kl.ADMIN: kl.CONFIRMED, kl.DATABASE: kl.SURE, kl.FROM_FILE: kl.SURE}.get(entry.meaning_from, kl.DOUBTFUL)
        return "<p>{}{}</p>".format(escape(text), self.tag(entry.meaning_from, state))

    def button(self, action: str, fields: Mapping[str, str], label: str, secondary: bool = False) -> str:
        inputs = "".join('<input type="hidden" name="{}" value="{}">'.format(escape(k), escape(v)) for k, v in fields.items())
        return '<form method="post" action="/admin/understood/{}">{}{}<button type="submit"{}>{}</button></form>'.format(
            action, self.hidden, inputs, ' class="secondary"' if secondary else "", self.say(label))

    def field(self, ident: str, name: str, label: str, value: str, placeholder: str = "") -> str:
        return ('<label for="{0}-{1}">{2}</label><input id="{0}-{1}" name="{1}" type="text" value="{3}" '
                'placeholder="{4}">').format(ident, name, self.say(label), escape(value), escape(placeholder))

    def select(self, ident: str, name: str, label: str, options: list[tuple[str, str]]) -> str:
        return '<label for="{0}-{1}">{2}</label><select id="{0}-{1}" name="{1}"><option value="">{3}</option>{4}</select>'.format(
            ident, name, self.say(label), self.say("UI-UNDERSTOOD-KEEP"),
            "".join('<option value="{}">{}</option>'.format(escape(v), text) for v, text in options))

    def form(self, subject: str, inner: str) -> str:
        return ('<form method="post" action="/admin/understood/change">{}<input type="hidden" name="subject" value="{}">{}'
                '<p><button type="submit">{}</button></p></form>').format(
                    self.hidden, escape(subject), inner, self.say("UI-UNDERSTOOD-SAVE"))

    # ---------------------------------------------------------------------------------------------- suggested questions

    def suggested(self) -> str:
        """The AI's words, each with what it means, ticked; one button."""
        rows = self.data.get("suggested") or []
        if not rows:
            return ""
        out = ['<section id="words"><h2>{}</h2><p class="muted">{}</p>'.format(
            self.say("UI-UNDERSTOOD-WORDS"), self.say("UI-UNDERSTOOD-WORDS-HELP")),
            '<form method="post" action="/admin/understood/words">{}<table>'.format(self.hidden)]
        for i, row in enumerate(rows):
            out.append('<tr><td><label><input type="checkbox" name="t_{0}" value="1" checked> {2}</label>'
                       '<input type="hidden" name="s_{0}" value="{1}"><input type="hidden" name="w_{0}" value="{2}"></td>'
                       '<td>{3}</td></tr>'.format(i, escape(row["subject"]), escape(row["word"]), escape(row["means"])))
        out.append('</table><button type="submit">{}</button></form></section>'.format(self.say("UI-UNDERSTOOD-WORDS-YES")))
        return "".join(out)

    def pairs(self) -> str:
        found = self.data.get("pairs") or {}
        drafts, published = found.get("drafts") or [], found.get("published") or []
        words = found.get("words") or []
        if not drafts and not published and not words:
            return ""
        lines = lambda text: escape(text).replace("\n", "<br>")  # noqa: E731
        out = ['<section id="pairs"><h2>{}</h2><p class="muted">{}</p>'.format(
            self.say("UI-PAIRS-TITLE"), self.say("UI-PAIRS-HELP"))]
        for d in drafts:
            out.append(
                '<form class="card" method="post" action="/admin/understood/pair" data-pair="{key}">{hidden}'
                '<input type="hidden" name="key" value="{key}"><label for="w-{key}">{label}</label>'
                '<input id="w-{key}" name="wording" type="text" value="{question}"><p>{means}</p>'
                '<p><strong>{says}</strong> {answer}</p><p><button type="submit" name="choice" value="yes">{yes}</button> '
                '<button type="submit" name="choice" value="no" class="secondary">{no}</button></p></form>'.format(
                    key=escape(d["key"]), hidden=self.hidden, label=self.say("UI-PAIRS-WORDING"),
                    question=escape(d["question"]), means=lines(d["means"]), says=self.say("UI-PAIRS-ANSWER"),
                    answer=lines(d["answer"]), yes=self.say("UI-PAIRS-YES"), no=self.say("UI-PAIRS-NO")))
        if words:
            out.append('<details><summary>{} ({})</summary><ul>'.format(self.say("UI-PAIRS-WORDS"), len(words)))
            for row in words:
                out.append('<li><strong>{}</strong> {}{}</li>'.format(
                    escape(row["phrase"]), lines(row["means"]),
                    self.button("share", {"key": str(row["id"])}, "UI-PAIRS-SHARE", True)))
            out.append('</ul></details>')
        if published:
            out.append('<details><summary>{} ({})</summary><ul>'.format(self.say("UI-PAIRS-PUBLISHED"), len(published)))
            for row in published:
                out.append('<li><strong>{}</strong> {} <span class="muted">{}</span>{}</li>'.format(
                    escape(row["phrase"]), lines(row["means"]), self.say("UI-MEAN-STATE-" + row["state"]),
                    self.button("unpublish", {"key": str(row["id"])}, "UI-PAIRS-REMOVE", True)))
            out.append('</ul></details>')
        return "".join(out) + "</section>"

    # ---------------------------------------------------------------------------------------------- new, and taken back

    def new_since(self) -> str:
        found = self.data["new"]
        if not found:
            return ""
        lines = []
        for one in found:
            table = self.table_name(one["table"])
            if one["why"] == lc.PROTECTED:
                key = "UI-UNDERSTOOD-NEW-PROTECTED-ONE" if one["count"] == 1 else "UI-UNDERSTOOD-NEW-PROTECTED-MANY"
                what = self.say(key, count=one["count"], table=gm.spoken(one["table"].split(".")[-1]))
            elif one["id"]:
                what = '<a href="/admin/understood?open={}#{}">{} ({})</a>'.format(
                    quote(one["id"]), _anchor(one["id"]), escape(gm.spoken(one["column"])), table)
            else:
                what = self.say("UI-UNDERSTOOD-NEW-GONE", table=gm.spoken(one["table"].split(".")[-1]))
            lines.append("<li>{}: {} <span class=\"muted\">{}</span></li>".format(
                what, self.say("UI-UNDERSTOOD-NEW-WHY-" + one["why"]), escape(one["on"])))
        return '<details class="u-new"><summary>{}</summary><ul>{}</ul></details>'.format(
            self.say("UI-UNDERSTOOD-NEW-SINCE", date=min(e["on"] for e in found), number=len(found)), "".join(lines))

    def taken(self) -> str:
        found = self.data["taken"]
        if not found:
            return ""
        lines = []
        for one in found:
            kind, table = one["kind"], self.table_name(one["table"])
            what = escape(gm.spoken(one["column"])) + " ({})".format(table) if one["column"] else table
            if kind == gm.Q_MEASURE:
                said_ = self.say("UI-UNDERSTOOD-SAID-" + one["choice"])
                if one["text"]:
                    said_ += ", " + self.say("UI-UNDERSTOOD-SAID-name", word=one["text"])
            elif kind == am.Q_LINK:
                what = "{} \u2192 {}".format(what, self.table_name(one["to"].rsplit(".", 1)[0]))
                said_ = self.say("UI-UNDERSTOOD-YES" if one["choice"] == am.ACCEPT else "UI-UNDERSTOOD-NO")
            elif kind == am.Q_NAME:
                said_ = self.say("UI-UNDERSTOOD-SAID-" + ("added" if one["choice"] == kl.NAME_USE else "removed"),
                                 word=one["text"])
            else:
                said_ = self.say("UI-UNDERSTOOD-SAID-" + kind, word=gm.spoken(one["text"]) if kind == am.Q_TIME else one["text"])
            lines.append('<div class="u-line u-taken"><p>{}: {}</p>{}</div>'.format(what, said_, self.button(
                "take-back", {"kind": kind, "subject": one["subject"]}, "UI-UNDERSTOOD-TAKE-BACK", True)))
        return "<details><summary>{}</summary>{}</details>".format(
            self.say("UI-UNDERSTOOD-DECISIONS", number=len(found)), "".join(lines))

    def finds(self) -> str:
        """What the AI found in the columns the rules left open: closed by it, or only listed; one button per table."""
        out = []
        for state, buttons in (("closed", ("open", "keep")), ("suggested", ("close", "keep"))):
            rows = [r for r in self.data.get("finds", ()) if r["state"] == state]
            if not rows:
                continue
            out.append("<h2>{}</h2>".format(self.say("UI-UNDERSTOOD-AI-" + state.upper())))
            for row in rows:
                forms = "".join(
                    '<form method="post" action="/admin/understood/ai-columns">{}<input type="hidden" name="table" value="{}">'
                    '<input type="hidden" name="state" value="{}"><button type="submit" name="choice" value="{}">{}</button>'
                    '</form>'.format(self.hidden, escape(row["table"]), state, choice,
                                     self.say("UI-UNDERSTOOD-AI-BUTTON-" + choice)) for choice in buttons)
                # not "u-doubt": that is a question with data-doubt, answered one by one
                out.append('<article class="card u-find"><p><strong>{}</strong>: {}</p><div class="u-buttons">{}</div></article>'
                           .format(escape(self.data["readable"](gm.spoken(row["table"].split(".")[-1]))),
                                   escape(", ".join(row["columns"])), forms))
        return "".join(out)

    # ---------------------------------------------------------------------------------------------- the doubts

    def doubts(self) -> str:
        found, limit = self.data["doubts"], self.data["limit"]
        out = ["<h2>{}</h2>".format(self.say("UI-UNDERSTOOD-DOUBTS" if found else "UI-UNDERSTOOD-NO-DOUBTS"))]
        for folded, chosen in ((False, found[:limit]), (True, found[limit:])):
            if not chosen:
                continue
            # one grid; each card carries its cause as its heading line, so the causes stay together without empty rows
            inner = '<div class="u-grid">{}</div>'.format("".join(self.doubt(d) for d in chosen))
            if folded:
                inner = "<details><summary>{}</summary>{}</details>".format(
                    self.say("UI-UNDERSTOOD-MORE-DOUBTS", number=len(chosen)), inner)
            out.append(inner)
        return "".join(out)

    def doubt(self, doubt: Mapping[str, Any]) -> str:
        entry, cause = self.entries[doubt["subject"]], doubt["cause"]
        if "items" in doubt:
            return self.group(doubt)
        name = self.plain(entry)
        values: dict[str, str] = {"name": name, "table": self.data["readable"](gm.spoken(entry.table.split(".")[-1])),
                                  "row": entry.row}
        ask, after = "UI-UNDERSTOOD-Q-" + cause, "UI-UNDERSTOOD-AFTER-" + cause
        if cause == "links":
            parent = entry.to.rsplit(".", 1)[0]
            values.update(child=self.row_of(entry.table), parent=self.row_of(parent), column=gm.spoken(entry.column))
        if doubt.get("click"):  # already in use: the Yes only takes the mark away
            after = "UI-UNDERSTOOD-AFTER-click"
        elif cause == "sums" and doubt["adding"] == gm.LAST:
            ask, after = "UI-UNDERSTOOD-Q-last", "UI-UNDERSTOOD-AFTER-last"
        buttons = "".join(self.button("answer", {"key": doubt["key"], "choice": choice}, label, choice == "no")
                          for choice, label in (("yes", "UI-UNDERSTOOD-YES"), ("no", "UI-UNDERSTOOD-NO"))
                          if doubt.get(choice) is not None)
        change = self.change_link(entry)
        return ('<article class="card u-doubt" data-doubt="{}"><p><span class="u-cause">{}:</span> <strong>{}</strong></p>'
                '{}<p class="muted">{} {}</p><div class="u-buttons">{}{}</div></article>').format(
                    escape(doubt["key"]), self.say("UI-UNDERSTOOD-CAUSE-" + cause), self.say(ask, **values),
                    self.asked(doubt),
                    self.say("UI-UNDERSTOOD-WHY", why=entry.evidence), self.say(after, **values), buttons, change)

    def asked(self, doubt: Mapping[str, Any]) -> str:
        """count31: how many questions waited for this Yes; nothing when none did."""
        number = doubt.get("questions") or 0
        return "<p><strong>{}</strong></p>".format(self.say("UI-UNDERSTOOD-ASKED", number=number)) if number else ""

    def change_link(self, entry: Any) -> str:
        table_entry = self.tables.get(entry.table)
        if table_entry is None:
            return ""
        return '<a href="/admin/understood?open={}#{}">{}</a>'.format(
            quote(entry.id), _anchor(table_entry.id), self.say("UI-UNDERSTOOD-CHANGE"))

    def joined(self, names: list[str]) -> str:
        return (", ".join(names[:-1]) + self.say("UI-UNDERSTOOD-AND") if len(names) > 1 else "") + names[-1]

    def group(self, doubt: Mapping[str, Any]) -> str:
        """One table, one proposal: what is added up, of what only the latest value counts. One Yes; single points under
        "Change". Everything the Yes covers is named in the proposal."""
        table = self.entries[doubt["subject"]]
        ticks, reasons, adds, latest = [], [], [], []
        for place, item in enumerate(doubt["items"]):
            entry = self.entries[item["subject"]]
            only = " <em>({})</em>".format(self.say("UI-UNDERSTOOD-NAME-ONLY")) if item["name_only"] else ""
            if entry.kind == gm.PRODUCT and len(entry.parts) > 2:  # the Yes covers the discount too: say it
                only += " ({})".format(self.say("UI-UNDERSTOOD-LESS-DISCOUNT"))
            (latest if item["adding"] == gm.LAST else adds).append(self.name(entry) + only)
            ticks.append('<label class="u-tick"><input type="checkbox" name="t_{0}" value="1" checked> {1}</label>'
                         '<input type="hidden" name="s_{0}" value="{2}"><input type="hidden" name="m_{0}" value="{3}">'
                         .format(place, self.name(entry), escape(entry.id), escape(item["mark"])))
            stored = self.joined([c for c, _ in entry.parts]) if entry.kind == gm.PRODUCT else entry.column
            after = "UI-UNDERSTOOD-AFTER-" + ("click" if item.get("click") else
                                              "last" if item["adding"] == gm.LAST else "sums")
            reasons.append("<li><strong>{}</strong> ({}): {}. {}</li>".format(
                self.name(entry), self.say("UI-UNDERSTOOD-STORED", name=stored), escape(entry.evidence),
                self.say(after, name=self.plain(entry))))
        parts = []
        for key, names in (("UI-UNDERSTOOD-P-ADD", adds), ("UI-UNDERSTOOD-P-LAST", latest)):
            if names:  # the names carry their own mark, so the sentence is put together after escaping
                parts.append(self.say(key, names="\x00").replace("\x00", self.joined(names)))
        button = '<button type="submit" name="choice" value="{}"{}>{}</button>'
        return ('<article class="card u-doubt" data-doubt="{key}"><p><span class="u-cause">{cause}:</span> '
                '<strong>{table}</strong></p>{asked}<p>{proposal}.</p><form method="post" action="/admin/understood/sums">{hidden}'
                '<input type="hidden" name="key" value="{key}"><div class="u-buttons">{yes}</div>'
                '<details><summary>{change}</summary>{ticks}<ul>{reasons}</ul><div class="u-buttons">{none}{table_link}</div>'
                '</details></form></article>').format(
                    key=escape(doubt["key"]), cause=self.say("UI-UNDERSTOOD-CAUSE-sums"), asked=self.asked(doubt),
                    table=self.table_name(table.table), proposal="; ".join(parts), hidden=self.hidden,
                    yes=button.format("yes", "", self.say("UI-UNDERSTOOD-YES")), change=self.say("UI-UNDERSTOOD-CHANGE"),
                    ticks="".join(ticks), reasons="".join(reasons),
                    none=button.format("none", ' class="secondary"', self.say("UI-UNDERSTOOD-NONE-OF")),
                    table_link=self.change_link(table))

    # ---------------------------------------------------------------------------------------------- one table

    def source(self, entry: Any) -> str:
        if not entry.source:
            return ""
        file, sheet, read_at = entry.source
        return '<p class="muted">{}</p>'.format(self.say("UI-UNDERSTOOD-SOURCE", file=file, sheet=sheet,
                                                          at=self.data["when"](read_at)))

    def documents(self) -> str:
        """The PDF files in a short list of their own: what each is, how far it was read and which right it needs."""
        found = self.data["documents"]
        if not found:
            return ""
        lines = []
        for e in found:
            first = [self.say("UI-UNDERSTOOD-DOC-" + e.doc_state)]
            if e.pages:
                first.insert(0, self.say("UI-UNDERSTOOD-DOC-PAGES", pages=e.pages))
            facts = []
            if e.unread and e.doc_state == kl.USED:
                facts.append(self.say("UI-UNDERSTOOD-DOC-UNREAD", pages=", ".join(map(str, e.unread))))
            if e.source and e.source[2]:
                facts.append(self.say("UI-UNDERSTOOD-DOC-READ", at=self.data["when"](e.source[2])))
            lines.append('<li><details><summary><strong>{}</strong> {}</summary><p>{}{}</p><p>{}</p>'
                         '<p class="muted">{}</p></details></li>'.format(
                escape(e.name), " ".join(first), escape(e.meaning),
                self.tag(e.meaning_from, kl.SURE) if e.meaning_from == kl.FROM_FILE else "",
                " ".join(facts), self.say("UI-UNDERSTOOD-DOC-RIGHT", right=e.evidence)))
        return '<h2>{}</h2><ul class="u-docs">{}</ul>'.format(self.say("UI-UNDERSTOOD-DOCS"), "".join(lines))

    def card(self, number: int, table: Any) -> str:
        mine = [e for e in self.entries.values() if e.table == table.table]
        columns = [e for e in mine if e.kind in (gm.COLUMN, gm.PRODUCT)]
        links = [e for e in mine if e.kind == gm.LINK and not e.unlikely]
        out = ['<article class="card" id="{}"><h3><span class="u-name">{}</span>{}</h3>'.format(
            _anchor(table.id), self.table_name(table.table), self.tag(table.origin, table.state))]
        out.append("<p>{}{}</p>".format(
            self.say("UI-UNDERSTOOD-ROW", row=self.row_of(table.table)),
            self.tag(table.row_from, kl.CONFIRMED if table.row_from == kl.ADMIN else kl.DOUBTFUL)
            if table.row_from in (kl.ADMIN, kl.AI, kl.LEARNED) else ""))
        judged = self.data["judged"].get(table.table) or {}
        if judged.get("kind"):  # what the one table judgement reads this table as, and whether it is sure
            kind, doubtful = judged["kind"], judged.get("state") == "doubtful"
            if doubtful and kind in ("thing", "organisation"):  # a guess between the two: never "companies" for a music track
                kind = "thing_or_organisation"
            unsure = " " + self.say("UI-UNDERSTOOD-NOT-SURE") if doubtful and kind != "unknown" else ""
            out.append('<p class="muted">{}{}</p>'.format(self.say("UI-UNDERSTOOD-KIND-" + kind), unsure))
        out.append(self.source(table))
        out.append(self.meaning(table))
        if self.names(table):
            out.append("<p>{} {}</p>".format(self.say("UI-UNDERSTOOD-NAMES"), self.names(table)))
        dates = [e for e in columns if e.role == gm.R_DATE and e.id not in self.data["protected"]]
        if dates:
            out.append("<p>{} {}</p>".format(self.say("UI-UNDERSTOOD-DATES"), ", ".join(
                self.name(e) + (" <strong>({})</strong>".format(self.say("UI-UNDERSTOOD-USUAL")) if e.id == table.date else "")
                + (self.tag(e.origin, e.state) if e.state == kl.DOUBTFUL else "") for e in dates)))
            if len(dates) > 1 and not table.date:  # the judgement did not dare to pick one
                out.append('<p class="muted">{}</p>'.format(self.say("UI-UNDERSTOOD-NO-USUAL")))
        for label, op in (("UI-UNDERSTOOD-ADDED", gm.OP_SUM), ("UI-UNDERSTOOD-LATEST", gm.OP_LAST)):
            found = []
            for e in columns:
                if e.id in self.data["protected"] or e.state == kl.REJECTED or e.id in self.data["flags"] or (
                        op == gm.OP_LAST and e.role != gm.R_STOCK and op not in e.ready):  # not every number has a latest value
                    continue
                if op in e.ready:
                    found.append(self.name(e))
                elif op in e.click:
                    found.append("{} <em>({})</em>".format(self.name(e), self.say("UI-UNDERSTOOD-UNCONFIRMED")))
                elif op in e.needs_yes and self.allows(e, gm.SUM if op == gm.OP_SUM else gm.LAST):
                    found.append("{} <em>({})</em>".format(self.name(e), self.say("UI-UNDERSTOOD-ASK-FIRST")))
            if found:
                out.append("<p>{} {}</p>".format(self.say(label), ", ".join(found)))
        sure = [e for e in links if e.state in (kl.SURE, kl.CONFIRMED)]
        perhaps = [e for e in links if e.state == kl.DOUBTFUL and not e.unlikely]
        if sure or perhaps:
            lines = ["<li>{}{}</li>".format(self.sentence(e, links), self.tag(e.origin, e.state)) for e in sure]
            lines += ["<li>{} {}{}</li>".format(self.say("UI-UNDERSTOOD-PERHAPS"), self.sentence(e, links),
                                               self.tag(e.origin, e.state)) for e in perhaps]
            out.append("<ul>{}</ul>".format("".join(lines)))
        used = [e for e in columns if e.kind == gm.COLUMN and e.state == kl.DOUBTFUL and e.role != gm.R_DATE
                and (e.ready or e.click) and not self.personal(e) and e.id not in self.data["ids"] and e.id not in self.data["waits"]
                and not any(op in (*e.click, *e.needs_yes) for op in (gm.OP_SUM, gm.OP_LAST))]
        if used:  # answers use these today: nothing to decide, only to know
            out.append('<p class="muted">{} {}</p>'.format(self.say("UI-UNDERSTOOD-USED"), ", ".join(map(self.name, used))))
        asked = self.data.get("columns", {}).get(table.table, [])
        for entry in asked:  # the one Yes of the table's NAMES: its own button, never part of a bulk answer
            proposal = entry["proposal"]
            if proposal.kind == gm.P_NAMES and entry["choice"] != gm.USE:
                out.append('<div class="u-names-closed"><p>{}</p>{}</div>'.format(
                    escape(proposal.reason), self.button("names", {"subject": proposal.subject},
                                                         "UI-UNDERSTOOD-NAMES-OPEN", secondary=True)))
        opened = {e["proposal"].subject for e in asked if columns_view.folded(e)}
        types = self.data.get("types")
        if opened and types:
            out.append(columns_view.hidden_columns(asked, number * 1000, self.say,
                                                   '<input type="hidden" name="csrf_token" value="{}">'.format(escape(self.csrf)),
                                                   time_types=types[0], group_types=types[1]))
        hidden = sum(self.personal(e) and e.state != kl.CONFIRMED and not (types and e.id in opened) for e in columns)
        if hidden:
            out.append("<p>{}</p>".format(self.say("UI-UNDERSTOOD-PERSONAL-ONE" if hidden == 1 else "UI-UNDERSTOOD-PERSONAL",
                                                   number=hidden)))
        out.append(self.more(number, table, columns, links, dates))
        return "".join(out) + "</article>"

    def sentence(self, link: Any, others: list[Any]) -> str:
        parent = link.to.rsplit(".", 1)[0]
        if parent == link.table:
            column = self.entries.get(f"{link.table}.{link.column}")
            said = " ".join([gm.spoken(link.column), *(words(column) if column is not None else [])]).casefold()
            boss = self.say("UI-UNDERSTOOD-MANAGER-WORD").casefold() in said
            return self.say("UI-UNDERSTOOD-LINK-SELF-MANAGER" if boss else "UI-UNDERSTOOD-LINK-SELF",
                            child=self.row_of(link.table), parent=self.row_of(parent))
        text = self.say("UI-UNDERSTOOD-LINK-" + link.count, child=self.row_of(link.table), parent=self.row_of(parent))
        if sum(o.to.rsplit(".", 1)[0] == parent for o in others) > 1:
            text += " " + self.say("UI-UNDERSTOOD-LINK-BY", column=gm.spoken(link.column))
        state = self.data["states"].get(link.id)
        if state is not None and state.proven:  # count31: in use without a Yes, and the card says why
            text += " " + self.say("UI-UNDERSTOOD-PROVEN")
        return text

    def more(self, number: int, table: Any, columns: list[Any], links: list[Any], dates: list[Any]) -> str:
        opened = self.open_id == table.id or any(e.id == self.open_id for e in (*columns, *links))
        ident = "t{}".format(number)
        inner = self.field(ident, "meaning", "UI-UNDERSTOOD-MEANING", said(table.meaning_from, table.meaning))
        inner += self.field(ident, "row", "UI-UNDERSTOOD-ROW-FIELD", said(table.row_from, table.row), table.row)
        inner += self.field(ident, "names", "UI-UNDERSTOOD-NAMES-FIELD", ", ".join(words(table)))
        if dates:
            inner += self.select(ident, "date", "UI-UNDERSTOOD-DATE-FIELD", [(e.column, self.name(e)) for e in dates])
        out = [self.form(table.id, inner)]
        stored = table.table.split(".")[-1]
        if self.shown_table(table.table).casefold() != gm.spoken(stored).casefold():
            out.append('<p class="muted">{}</p>'.format(self.say("UI-UNDERSTOOD-STORED", name=stored)))
        out += [self.link_line(link, links) for link in links]
        out += [self.column("t{}c{}".format(number, place), e) for place, e in enumerate(columns, 1) if not self.personal(e)]
        return '<details{}><summary>{}</summary>{}</details>'.format(
            " open" if opened else "", self.say("UI-UNDERSTOOD-MORE", number=len(columns)), "".join(out))

    def link_line(self, link: Any, others: list[Any]) -> str:
        state = self.data["states"].get(link.id)
        yes = self.button("change", {"subject": link.id, "choice": "accept"}, "UI-UNDERSTOOD-YES") \
            if state is not None and may_accept(state) and link.state != kl.CONFIRMED else ""
        no = self.button("change", {"subject": link.id, "choice": "reject"}, "UI-UNDERSTOOD-NO", True) \
            if state is not None and link.state != kl.REJECTED else ""
        return '<div class="u-line"><p>{}{}</p><div class="u-buttons">{}{}</div></div>'.format(
            self.sentence(link, others), self.tag(link.origin, link.state), yes, no)

    def unlikely(self) -> str:
        found = [e for e in self.entries.values() if e.kind == gm.LINK and e.unlikely and e.state != kl.REJECTED]
        if not found:
            return ""
        return "<details><summary>{}</summary>{}</details>".format(
            self.say("UI-UNDERSTOOD-UNLIKELY", number=len(found)), "".join(self.link_line(e, found) for e in found))

    # ---------------------------------------------------------------------------------------------- the order of the cards

    def personal(self, entry: Any) -> bool:
        return entry.id in self.data["protected"] or (entry.role == gm.R_PERSONAL and not entry.ready and not entry.click)

    def allows(self, entry: Any, choice: str) -> bool:
        proposal = self.data["proposals"].get(entry.id)
        return proposal is not None and choice in proposal.allowed

    def cards(self) -> str:
        """Tables with figures first, then the others; pure link tables last and folded."""
        figures = (gm.R_AMOUNT, gm.R_QUANTITY, gm.R_PRICE, gm.R_SCORE, gm.R_STOCK)
        first: list[str] = []
        other: list[str] = []
        joins: list[str] = []
        for number, table in enumerate(self.data["tables"], 1):
            mine = [e for e in self.entries.values() if e.table == table.table]
            roles = [e.role for e in mine if e.kind == gm.COLUMN]
            pure = sum(e.kind == gm.LINK and not e.unlikely for e in mine) > 1 and all(r in (gm.R_ID, gm.R_DATE) for r in roles)
            (joins if pure else first if any(r in figures for r in roles) else other).append(self.card(number, table))
        out = '<h2>{}</h2><div class="u-grid">{}</div>'.format(self.say("UI-UNDERSTOOD-TABLES"), "".join(first + other))
        if joins:
            out += '<details><summary>{}</summary><div class="u-grid">{}</div></details>'.format(
                self.say("UI-UNDERSTOOD-LINK-TABLES", number=len(joins)), "".join(joins))
        return out

    def column(self, ident: str, entry: Any) -> str:
        inner = self.field(ident, "meaning", "UI-UNDERSTOOD-MEANING", said(entry.meaning_from, entry.meaning)) \
            if entry.kind == gm.COLUMN else ""
        inner += self.field(ident, "names", "UI-UNDERSTOOD-NAMES-FIELD", ", ".join(words(entry)))
        proposal = self.data["proposals"].get(entry.id)
        if proposal is not None:
            kind = "UI-COLUMNS-KIND-DECIMAL" if entry.role in _NUMBER_ROLES else "UI-COLUMNS-KIND-TEXT"
            choices = [c for c in proposal.allowed if c != gm.HIDDEN] + [gm.HIDDEN]
            inner += self.select(ident, "choice", "UI-UNDERSTOOD-USE-FIELD",
                                 [(c, self.say(columns_view.choice_key(c, kind, proposal.kind))) for c in choices])
        return '<details class="u-line" id="{}"{}><summary>{}{}</summary>{}<p>{}</p>{}</details>'.format(
            _anchor(entry.id), " open" if entry.id == self.open_id else "", self.name(entry),
            self.tag(entry.origin, entry.state), self.meaning(entry), self.names(entry), self.form(entry.id, inner))


def _anchor(ident: str) -> str:
    return "e-" + "".join(c if c.isalnum() else "-" for c in ident)
