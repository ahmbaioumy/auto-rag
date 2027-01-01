"""The settings pages of the new core for an administrator who is not technical.

What may be changed and which values are allowed is decided by the engine (engine/core_options.py with
config/core_settings.yaml); the words are in core_settings_texts.yaml and strings.proposal.yaml. A page never shows a
setting's internal name or a structured value. A setting that protects numbers or privacy is changed only after a second
confirmation, and an import leaves it as it is unless the administrator ticks it.
"""
from __future__ import annotations

import datetime
import json
import re
import secrets
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import core_options, live_switch
from autorag.engine.core_options import Rule
from autorag.tools.config_loader import shared_yaml
from autorag.ui.admin_pages import AdminContext, done, guard, _escape, _hidden, _t
from autorag.ui.model_pages import sql_switch_form

_TEXTS = Path(__file__).with_name("core_settings_texts.yaml")
_SETTINGS = Path(__file__).with_name("settings.proposal.yaml")
_BASE = "/admin/core-settings"
_SCRIPT = '<script src="/static/lists.js" defer></script>'  # closes the lists; without it they stay open
_CHAT_PARTS = {"question_plan": "CORE-CHAT-QUESTIONS", "dialog_": "CORE-CHAT-LEADING",
               "whole_sentence": "CORE-CHAT-WHOLE", "read_words": "CORE-CHAT-WORDS",
               "meanings": "CORE-CHAT-MEMORY", "stable_beginning": "CORE-CHAT-READY"}
GROUPS = {  # page -> (title, sections)
    "reading": ("CORE-GROUP-READING", ("build", "build_route", "report_rules")),
    "joining": ("CORE-GROUP-JOINING", ("topic_table",)),
    "checks": ("CORE-GROUP-CHECKS", ("generated_measures", "business_figures")),
    "chat": ("CORE-GROUP-CHAT", ("answer", "chat_history")),
    "copy": ("CORE-GROUP-COPY", ("copy_writer", "update")),
    "pages": ("CORE-GROUP-PAGES", ("doc_ingest", "doc_retrieval", "metadata_exchange")),
    "web": ("CORE-GROUP-WEB", ("web_read",)),
}
_PROMPT_NAMES = {key: "CORE-PROMPT-" + key.removeprefix("build_").removesuffix("_prompt").replace("_", "-").upper()
                 for key in core_options.PROMPTS}
_WHEN = {"chat_history": "CORE-WHEN-PAGE", "answer": "CORE-WHEN-RESTART", "update": "CORE-WHEN-RESTART", "doc_retrieval": "CORE-WHEN-NOW", "report_rules": "CORE-WHEN-NOW", "business_figures": "CORE-WHEN-NOW", "metadata_exchange": "CORE-WHEN-RESTART"}
_BLOCKED_NAMES = ("password", "secret", "api_key", "credential", "company_address", "hostname", "email",
                  "server_address", "server", "host", "url", "key", "token")
_PRIVATE_VALUE = re.compile(  # an address, a sign-in or a key written inside a value
    r"[a-z][a-z0-9+.-]*://\S|\bwww\.\S|[\w.+-]+@[\w-]+\.\w|\b(?:\d{1,3}\.){3}\d{1,3}\b|\\\\[\w.-]+\\|"
    r"\b(?:password|passwd|pwd|secret|token|api[ _-]?key|server|host)\s*[:=]\s*\S", re.IGNORECASE)
_PENDING_MOST = 50


def texts() -> Mapping[str, Any]:
    return shared_yaml(_TEXTS)


def name_of(ctx: AdminContext, dotted: str) -> str:
    """The plain name of a setting or instruction; never its internal name."""
    section, _, key = dotted.partition(".")
    if section == "prompts" and key in _PROMPT_NAMES:
        return _plain(ctx, _PROMPT_NAMES[key])
    entry = texts()["settings"].get(dotted)
    return entry[0] if entry else _plain(ctx, "CORE-UNKNOWN-SETTING")


def _plain(ctx: AdminContext, key: str, **values: Any) -> str:
    """A catalogue text, not yet escaped."""
    from autorag.ui.server import _text

    return _text(ctx.config, key, **values)


def _number(value: float) -> str:
    return str(int(value)) if value == int(value) else repr(float(value))


def shown(ctx: AdminContext, rule: Rule, value: Any) -> str:
    """A value as the page says it."""
    labels = texts()["choices"]
    if rule.kind == "switch":
        return _plain(ctx, "CORE-ON" if value else "CORE-OFF")
    if rule.kind in ("onoff", "choice"):
        return labels[value]
    if rule.kind == "multi":
        return ", ".join(labels[item] for item in value)
    if rule.kind == "lines":
        return ", ".join(map(str, value)) if value else _plain(ctx, "CORE-NONE")
    return core_options.as_shown(rule, value)


def _current(ctx: AdminContext, rule: Rule) -> Any:
    return ctx.config.engine_setting(rule.section, rule.key)


def _store(ctx: AdminContext) -> Path | None:
    base = getattr(ctx.config, "settings_file", lambda: None)()
    return None if base is None else core_options.options_file(base)


def damage_notice(ctx: AdminContext) -> str:
    """The sentence an administrator must see when saved values cannot be used; "" when all is well."""
    path = _store(ctx)
    if path is None:
        return ""
    state = core_options.load(path)
    if state.damaged:
        key = "CORE-DAMAGED-LAST" if core_options.good_file(path).is_file() else "CORE-DAMAGED"
        return '<p class="error-card" role="alert">{}</p>'.format(_t(ctx, key))
    if state.bad:
        names = ", ".join(dict.fromkeys(name_of(ctx, dotted) for dotted in state.bad))
        return '<p class="error-card" role="alert">{}</p>'.format(_t(ctx, "CORE-BAD-VALUES", names=names))
    return ""


def rules_of(group: str) -> list[Rule]:
    sections = GROUPS[group][1]
    return [rule for rule in core_options.rules().values() if rule.section in sections]


def group_of(rule: Rule) -> str:
    return next(name for name, (_title, sections) in GROUPS.items() if rule.section in sections)


def _range_text(ctx: AdminContext, rule: Rule) -> str:
    unit = texts()["units"].get(rule.unit, "")
    return _plain(ctx, "CORE-RANGE", low=_number(rule.low), high=_number(rule.high), unit=unit).strip()


def _effects(ctx: AdminContext, rule: Rule, higher: str, lower: str) -> str:
    labels = texts()["choices"]
    if rule.kind in ("switch", "onoff"):
        pairs = ((_plain(ctx, "CORE-IF-ON"), higher.removeprefix("On: ")),
                 (_plain(ctx, "CORE-IF-OFF"), lower.removeprefix("Off: ")))
    elif rule.kind == "choice" and len(rule.choices) == 2:
        pairs = ((labels[rule.choices[0]], higher), (labels[rule.choices[1]], lower))
    elif rule.kind in ("int", "float"):
        pairs = ((_plain(ctx, "CORE-HIGHER"), higher), (_plain(ctx, "CORE-LOWER"), lower))
    else:
        pairs = (("", higher), ("", lower))
    return "".join("<li>{}{}</li>".format("<strong>{}:</strong> ".format(_escape(head)) if head else "", _escape(text))
                   for head, text in pairs)


def _control(ctx: AdminContext, rule: Rule, ident: str, name: str, value: Any,
             form: Mapping[str, str] | None) -> str:
    """The input of one setting. `form`: what a refused form held, shown again."""
    field, labels = _escape(rule.dotted), texts()["choices"]
    typed = None
    if form is not None:
        typed = form.get("v:" + rule.dotted)
        if rule.kind in ("switch", "onoff") and "h:" + rule.dotted in form:
            value = typed is not None
        elif rule.kind == "multi" and "h:" + rule.dotted in form:
            value = [choice for choice in rule.choices if f"m:{rule.dotted}:{choice}" in form]
        elif rule.kind == "choice" and typed is not None:
            value = typed
    presence = _hidden("h:" + rule.dotted, "1")
    if rule.kind in ("switch", "onoff"):
        checked = " checked" if value in (True, "on") else ""
        return '{}<label class="switch-row" for="{}"><input id="{}" class="switch" type="checkbox" role="switch" name="v:{}" value="on"{}>' \
               "<span>{}</span></label>".format(presence, ident, ident, field, checked, _escape(name))
    if rule.kind == "multi":
        boxes = "".join('<label class="check"><input type="checkbox" name="m:{}:{}" value="on"{}> {}</label>'.format(
            field, _escape(choice), " checked" if choice in value else "", _escape(labels[choice])) for choice in rule.choices)
        return "{}<fieldset><legend>{}</legend>{}</fieldset>".format(presence, _escape(name), boxes)
    label = '<label for="{}">{}</label>'.format(ident, _escape(name))
    if rule.kind == "choice":
        options = "".join('<option value="{}"{}>{}</option>'.format(
            _escape(choice), " selected" if choice == value else "", _escape(labels[choice])) for choice in rule.choices)
        return '{}<select id="{}" name="v:{}">{}</select>'.format(label, ident, field, options)
    if rule.kind == "lines":
        text = typed if typed is not None else "\n".join(map(str, value))
        return '{}<textarea id="{}" name="v:{}" rows="4">{}</textarea><p class="muted">{}</p>'.format(
            label, ident, field, _escape(text), _t(ctx, "CORE-ONE-PER-LINE"))
    step = "1" if rule.kind == "int" and rule.scale == 1 else "any"
    return ('{}<span class="number-row"><input id="{}" name="v:{}" type="number" inputmode="decimal" value="{}" min="{}" '
            'max="{}" step="{}"><span>{}</span></span><p class="muted">{}</p>').format(
                label, ident, field, _escape(typed if typed is not None else shown(ctx, rule, value)), _number(rule.low),
                _number(rule.high), step, _escape(texts()["units"].get(rule.unit, "")), _escape(_range_text(ctx, rule)))


def _setting(ctx: AdminContext, rule: Rule, error: str = "", form: Mapping[str, str] | None = None,
             focus: bool = False, compact: bool = False) -> str:
    name, help_, higher, lower = texts()["settings"][rule.dotted]
    value = _current(ctx, rule)
    ident = "s-" + rule.dotted.replace(".", "-")
    changed = value != rule.default
    marks = '<span class="mark open changed">{}</span>'.format(_t(ctx, "CORE-CHANGED")) if changed else ""
    if rule.protects:
        marks += '<span class="mark problem">{}</span>'.format(_t(ctx, "CORE-PROTECTS-" + rule.protects.upper()))
    reset = ('<button type="submit" class="linklike" form="core-reset" name="name" value="{}">{}</button>'.format(
        _escape(rule.dotted), _t(ctx, "CORE-BACK")) if changed else "")
    control = _control(ctx, rule, ident, name, value, form)
    if focus:  # the browser jumps to it
        control = re.sub(r' name="(?=[vm]:)', ' autofocus name="', control, count=1)
    effects = '<ul class="effects muted">{}</ul>'.format(_effects(ctx, rule, higher, lower))
    if compact:  # on top of the page: two sentences and the recommended value; the rest one click away, nothing removed
        sentences = re.split(r"(?<=\.) ", help_)
        help_, rest = " ".join(sentences[:2]), " ".join(sentences[2:])
        effects = '<details class="what"><summary>{}</summary>{}{}</details>'.format(
            _t(ctx, "CORE-WHAT"), "<p>{}</p>".format(_escape(rest)) if rest else "", effects)
    return ('<article class="opt" id="{}">{}<p class="marks">{}</p><p>{}</p>{}<p class="muted">{} <strong>{}</strong> · {}</p>'
            '{}{}</article>').format(
                "o-" + ident, control, marks, _escape(help_),
                '<p class="field-error" role="alert">{}</p>'.format(_escape(error)) if error else "",
                _t(ctx, "CORE-RECOMMENDED"), _escape(shown(ctx, rule, rule.default)), _t(ctx, "CORE-WHEN-LIVE" if rule.dotted == _LIVE else _WHEN.get(rule.section, "CORE-WHEN-BUILD")),
                effects, (_live_lines(ctx) if rule.dotted == _LIVE else "") + reset)


_LIVE = "answer.live_source"  # the one switch that says where figures come from


def _live_file(path: Path) -> Path:
    return path.with_name(path.name + ".live_source.json")


def _live_lines(ctx: AdminContext) -> str:
    """Under the switch: who changed it and when, and the sources it cannot read live, by name."""
    out = []
    path = _store(ctx)
    try:
        changed = json.loads(_live_file(path).read_text(encoding="utf-8")) if path is not None else None
    except (OSError, ValueError):
        changed = None
    if changed:
        out.append(_t(ctx, "CORE-LIVE-CHANGED", who=changed["by"], when=changed["at"]))
    names = live_switch.not_live(ctx.config.load())
    if names:
        out.append(_t(ctx, "CORE-LIVE-NOT", names=", ".join(names)))
    out.append(_t(ctx, "CORE-LIVE-DOCUMENTS"))
    return "".join('<p class="muted">{}</p>'.format(line) for line in out)


def _csrf(request: Request) -> str:
    return _hidden("csrf_token", request.cookies.get("csrf", ""))


def _back(ctx: AdminContext, href: str = _BASE, key: str = "CORE-ALL-GROUPS") -> str:
    return '<p><a href="{}">← {}</a></p>'.format(href, _t(ctx, key))


def _layout(group: str) -> tuple[list[Rule], list[tuple[str, list[Rule]]], list[Rule]]:
    """(settings on top of the page, named groups under "Advanced", rare ones, also under "Advanced")."""
    rules = rules_of(group)
    regular = [rule for rule in rules if not rule.rare]
    rare = [rule for rule in rules if rule.rare]
    web = shared_yaml(_SETTINGS)["web"]
    count = int(web["chat_open_settings" if group == "chat" else "group_open_settings"]["default"])
    if group != "chat":
        regular.sort(key=lambda rule: rule.dotted not in web["group_main_settings"]["default"])  # these first, else as listed
        rest = regular[count:]
        return regular[:count], [("CORE-ADV-COMMON", rest)] if rest else [], rare
    by_name = {rule.dotted: rule for rule in regular}
    first = [by_name[name] for name in web["chat_main_settings"]["default"] if name in by_name][:count]
    parts: dict[str, list[Rule]] = {}
    for rule in regular:
        if rule in first:
            continue
        heading = next((label for prefix, label in _CHAT_PARTS.items() if rule.key.startswith(prefix)),
                       "CORE-CHAT-OTHER")
        parts.setdefault(heading, []).append(rule)
    return first, sorted(parts.items(), key=lambda part: part[0] == "CORE-CHAT-OTHER"), rare


def spot(dotted: str) -> tuple[str, str]:
    """(query, fragment) that open the closed list holding a setting and jump to it; empty when it is open anyway."""
    rule = core_options.rules().get(dotted)
    if rule is None or rule in _layout(group_of(rule))[0]:
        return "", ""
    return "at=" + dotted, "#o-s-" + dotted.replace(".", "-")


def group_page(ctx: AdminContext, request: Request, group: str, errors: Mapping[str, str] | None = None,
               typed: Mapping[str, str] | None = None) -> str:
    errors = errors or {}
    rules = rules_of(group)
    first, parts, rare = _layout(group)
    ordered = [*first, *(rule for _heading, members in parts for rule in members), *rare]
    focus = next((rule.dotted for rule in ordered if rule.dotted in errors), "")
    wanted = {*errors, request.query_params.get("at", "")}

    def block(members: list[Rule], compact: bool = False) -> str:
        return "".join(_setting(ctx, rule, errors.get(rule.dotted, ""), typed, rule.dotted == focus, compact)
                       for rule in members)

    def shut(members: list[Rule]) -> str:  # open as sent; the script closes it unless it holds what was asked for
        asked = request.query_params.get("open") or any(rule.dotted in wanted for rule in members)
        return "" if asked else " data-close"

    def closed_list(kind: str, summary: str, members: list[Rule]) -> str:
        return '<details class="{}" open{}><summary>{}</summary>{}</details>'.format(kind, shut(members), summary, block(members))

    body = [_back(ctx), "<h1>{}</h1>".format(_t(ctx, GROUPS[group][0])), damage_notice(ctx)]
    if any(rule.protects for rule in rules):
        body.append('<p class="warn">{}</p>'.format(_t(ctx, "CORE-PROTECTED-WARNING")))
    if request.query_params.get("saved"):
        body.append('<p class="works" role="status">{}</p>'.format(_t(ctx, "CORE-SAVED")))
    if errors:
        body.append('<p class="error-card" role="alert">{}</p>'.format(_t(ctx, "CORE-REFUSED")))
    body.append('<form class="core-form" method="post" action="{}/group/{}" novalidate>{}'.format(
        _BASE, group, _csrf(request)))
    body.append('<div class="save-bar"><button type="submit">{}</button></div>'.format(_t(ctx, "CORE-SAVE")))
    body.append(block(first, True))
    under = [rule for _heading, members in parts for rule in members] + rare
    if under:
        body.append('<details class="more advanced" open{}><summary>{}</summary><div class="layer-search-box" hidden>'
                    '<label class="layer-search-label" for="opt-search">{}</label>'
                    '<input id="opt-search" class="opt-search" type="search"></div>'.format(
                        shut(under), _t(ctx, "CORE-ADVANCED", count=len(under)), _t(ctx, "CORE-ADVANCED-SEARCH")))
        body.extend(closed_list("more chat-more", "{} ({})".format(_t(ctx, heading), len(members)), members)
                    for heading, members in parts)
        if rare:
            body.append(closed_list("more", _t(ctx, "CORE-MORE", count=len(rare)), rare))
        body.append('</details>')
    body.append('</form>')
    body.append('<form id="core-reset" method="post" action="{}/reset">{}</form>'.format(_BASE, _csrf(request)))
    body.append(_SCRIPT)
    return "".join(body)


def matches(word: str) -> list[Rule]:
    """Search by the words a person sees."""
    wanted = word.casefold().split()
    found = []
    for rule in core_options.rules().values():
        said = " ".join(texts()["settings"][rule.dotted]).casefold()
        if wanted and all(part in said for part in wanted):
            found.append(rule)
    return found


def start_page(ctx: AdminContext, request: Request) -> str:
    word = request.query_params.get("q", "").strip()
    body = ["<h1>{}</h1><p>{}</p>".format(_t(ctx, "CORE-TITLE"), _t(ctx, "CORE-INTRO")), damage_notice(ctx),
            '<form method="get" action="{}" class="core-search"><label for="core-search">{}</label>'
            '<input id="core-search" name="q" value="{}"><button type="submit">{}</button></form>'.format(
                _BASE, _t(ctx, "CORE-SEARCH"), _escape(word), _t(ctx, "CORE-FIND"))]
    if word:
        hits = matches(word)
        items = "".join('<li><a href="{}/group/{}{}#o-s-{}">{}</a> <span class="muted">{} · {}</span></li>'.format(
            _BASE, group_of(rule), "?" + spot(rule.dotted)[0] if spot(rule.dotted)[0] else "", rule.dotted.replace(".", "-"),
            _escape(texts()["settings"][rule.dotted][0]), _t(ctx, GROUPS[group_of(rule)][0]),
            _escape(shown(ctx, rule, _current(ctx, rule)))) for rule in hits)
        body.append('<section class="card search-hits"><p>{}</p><ul>{}</ul></section>'.format(
            _t(ctx, "CORE-FOUND", count=len(hits)), items))
    tiles = []
    for group, (title, _sections) in GROUPS.items():
        rules = rules_of(group)
        changed = sum(1 for rule in rules if _current(ctx, rule) != rule.default)
        note = _t(ctx, "CORE-COUNT", count=len(rules))
        if changed:
            note += " · " + _t(ctx, "CORE-COUNT-CHANGED", count=changed)
        tiles.append((f"{_BASE}/group/{group}", _t(ctx, title), note))
    tiles.append((f"{_BASE}/instructions", _t(ctx, "CORE-GROUP-PROMPTS"), _t(ctx, "CORE-TILE-PROMPTS")))
    tiles.append((f"{_BASE}/file", _t(ctx, "CORE-GROUP-FILE"), _t(ctx, "CORE-TILE-FILE")))
    body.append('<div class="tiles">{}</div>'.format("".join(
        '<a class="tile" href="{}"><strong>{}</strong><span class="muted">{}</span></a>'.format(*tile) for tile in tiles)))
    body.append(sql_switch_form(ctx, _escape(request.cookies.get("csrf", ""))))
    return "".join(body)


def _prompt(ctx: AdminContext, key: str) -> str:
    return ctx.config.load_prompt(key)


def instructions_page(ctx: AdminContext, request: Request, error: str = "",
                      typed: Mapping[str, str] | None = None) -> str:
    typed = typed or {}
    body = [_back(ctx), "<h1>{}</h1>".format(_t(ctx, "CORE-GROUP-PROMPTS")), damage_notice(ctx),
            '<p class="warn">{}</p>'.format(_t(ctx, "CORE-PROMPT-WARNING"))]
    if request.query_params.get("saved"):
        body.append('<p class="works" role="status">{}</p>'.format(_t(ctx, "CORE-SAVED")))
    if error:
        body.append('<p class="error-card" role="alert">{}</p>'.format(_escape(error)))
    body.append('<form class="core-form" method="post" action="{}/instructions">{}'.format(_BASE, _csrf(request)))
    for key in core_options.PROMPTS:
        current, default = _prompt(ctx, key), core_options.default_prompt(key)
        changed = current != default
        body.append('<details class="opt"{}><summary>{}{}</summary><label for="p-{}">{}</label>'
                    '<textarea id="p-{}" name="{}" rows="12">{}</textarea>{}</details>'.format(
                        " open" if "v:" + key in typed else "", _escape(name_of(ctx, "prompts." + key)),
                        ' <span class="mark open changed">{}</span>'.format(_t(ctx, "CORE-CHANGED")) if changed else "",
                        key, _t(ctx, "CORE-PROMPT-TEXT"), key, "v:" + key, _escape(typed.get("v:" + key, current)),
                        '<button type="submit" class="linklike" form="core-reset" name="name" value="prompts.{}">{}</button>'.format(
                            key, _t(ctx, "CORE-BACK")) if changed else ""))
    body.append('<button type="submit">{}</button></form>'.format(_t(ctx, "CORE-SAVE")))
    body.append('<form id="core-reset" method="post" action="{}/reset">{}</form>'.format(_BASE, _csrf(request)))
    body.append(_SCRIPT)
    return "".join(body)


# ---- a form -> the changes it asks for -----------------------------------------------------------------------------------

def read_form(ctx: AdminContext, group: str, data: Mapping[str, str]) -> tuple[dict[str, Any], dict[str, str]]:
    """(changed values, refusals by setting). A setting the form did not send stays as it is."""
    changes: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for rule in rules_of(group):
        dotted, field = rule.dotted, "v:" + rule.dotted
        current = _current(ctx, rule)
        if rule.kind in ("switch", "onoff", "multi"):
            if "h:" + dotted not in data:
                continue
            if rule.kind == "switch":
                value: Any = field in data
            elif rule.kind == "onoff":
                value = "on" if field in data else "off"
            else:
                value = [choice for choice in rule.choices if f"m:{dotted}:{choice}" in data]
        elif field not in data:
            continue
        elif rule.kind == "choice":
            value = data[field]
        elif rule.kind == "lines":
            value = [line.strip() for line in data[field].splitlines() if line.strip()]
            if rule.default and not isinstance(rule.default[0], str):
                try:
                    value = [type(rule.default[0])(line) for line in value]
                except ValueError:
                    value = None
        else:
            text = data[field].strip()
            if text == shown(ctx, rule, current):
                continue
            try:
                number = Decimal(text.replace(",", ".")) * core_options.exact(rule.scale)
                if not number.is_finite() or number.adjusted() > 20:
                    value = None
                elif rule.kind != "int":
                    value = float(number)
                elif number == number.to_integral_value():
                    value = int(number)
                elif rule.scale > 1:  # a part of the stored unit (byte) would have to be cut off
                    errors[dotted] = _plain(ctx, "CORE-REFUSED-EXACT", name=name_of(ctx, dotted))
                    continue
                else:
                    value = float(number)
            except ArithmeticError:  # not a number
                value = None
        if value == current:
            continue
        if core_options.value_allowed(rule.section, rule.key, value):
            changes[dotted] = value
        else:
            errors[dotted] = _refusal(ctx, rule)
    return changes, errors


def _refusal(ctx: AdminContext, rule: Rule) -> str:
    name = texts()["settings"][rule.dotted][0]
    if rule.kind in ("int", "float"):
        return _plain(ctx, "CORE-REFUSED-NUMBER", name=name, range=_range_text(ctx, rule))
    if rule.kind == "multi":
        return _plain(ctx, "CORE-REFUSED-TICK", name=name)
    if rule.kind == "lines":
        return _plain(ctx, "CORE-REFUSED-LINES", name=name, count=core_options.LINE_ITEMS)
    return _plain(ctx, "CORE-REFUSED-CHOICE", name=name)


def protected(dotted: str) -> bool:
    rule = core_options.rules().get(dotted)
    return dotted.startswith("prompts.") or bool(rule and rule.protects)


def _value_of(ctx: AdminContext, dotted: str) -> Any:
    section, _, key = dotted.partition(".")
    return _prompt(ctx, key) if section == "prompts" else ctx.config.engine_setting(section, key)


def _after(dotted: str, value: Any) -> Any:
    """What holds after the change; None in a change means back to recommended."""
    if value is not None:
        return value
    section, _, key = dotted.partition(".")
    return core_options.default_prompt(key) if section == "prompts" else core_options.rules()[dotted].default


def _said(ctx: AdminContext, dotted: str, value: Any) -> str:
    rule = core_options.rules().get(dotted)
    return shown(ctx, rule, value) if rule else value


def _change_list(ctx: AdminContext, changes: Mapping[str, Any]) -> str:
    items = []
    for dotted, value in changes.items():
        old, new = _said(ctx, dotted, _value_of(ctx, dotted)), _said(ctx, dotted, _after(dotted, value))
        if dotted.startswith("prompts."):
            items.append('<li><strong>{}</strong><p class="muted">{}</p><pre>{}</pre><p class="muted">{}</p><pre>{}</pre></li>'.format(
                _escape(name_of(ctx, dotted)), _t(ctx, "CORE-OLD"), _escape(old), _t(ctx, "CORE-NEW"), _escape(new)))
        else:
            items.append("<li><strong>{}</strong>: {} &rarr; {}</li>".format(
                _escape(name_of(ctx, dotted)), _escape(old), _escape(new)))
    return '<ul class="changes">{}</ul>'.format("".join(items))


# ---- the file: export and import ------------------------------------------------------------------------------------------

def safe_export(values: Mapping[str, Mapping[str, Any]]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """(what may leave the app, the names left out): no password, key or address, neither by its name nor inside a value."""
    def private(value: Any) -> bool:
        if isinstance(value, str):
            return bool(_PRIVATE_VALUE.search(value))
        if isinstance(value, dict):
            return any(private(item) for item in (*value.keys(), *value.values()))
        return isinstance(value, list) and any(private(item) for item in value)

    clean: dict[str, dict[str, Any]] = {}
    left: list[str] = []
    for section, entries in values.items():
        for key, value in entries.items():
            low = str(key).casefold()
            named = low in _BLOCKED_NAMES or low.endswith(tuple("_" + word for word in _BLOCKED_NAMES if word != "url"))
            named = named and f"{section}.{key}" not in core_options.rules()  # "chars per token" is a size, not a key
            if named or private(value):
                left.append(f"{section}.{key}")
            else:
                clean.setdefault(section, {})[key] = value
    return clean, left


def export_values(ctx: AdminContext) -> tuple[dict[str, dict[str, Any]], list[str]]:
    values: dict[str, dict[str, Any]] = {}
    for rule in core_options.rules().values():
        values.setdefault(rule.section, {})[rule.key] = _current(ctx, rule)
    for key in core_options.PROMPTS:
        values.setdefault("prompts", {})[key] = _prompt(ctx, key)
    return safe_export(values)


def read_import(incoming: Any) -> tuple[dict[str, Any], int, str]:
    """(values by name, entries that are not on any page, the first refused name or "?"; "" = the file is usable)."""
    if not isinstance(incoming, dict) or not incoming or not all(isinstance(group, dict) for group in incoming.values()):
        return {}, 0, "?"
    hidden = core_options.left_out()
    values: dict[str, Any] = {}
    skipped = 0
    for section, entries in incoming.items():
        for key, value in entries.items():
            dotted = f"{section}.{key}"
            if section == "prompts" and key in core_options.PROMPTS:
                ok = core_options.prompt_allowed(key, value)
            elif dotted in core_options.rules():
                ok = core_options.value_allowed(section, key, value)
            elif dotted in hidden:
                skipped += 1
                continue
            else:
                return {}, 0, "?"
            if not ok:
                return {}, 0, dotted
            values[dotted] = value
    return values, skipped, ""


def file_page(ctx: AdminContext, request: Request, error: str = "") -> str:
    _clean, left = export_values(ctx)
    body = [_back(ctx), "<h1>{}</h1>".format(_t(ctx, "CORE-GROUP-FILE")), damage_notice(ctx),
            "<h2>{}</h2><p>{}</p>".format(_t(ctx, "CORE-EXPORT-TITLE"), _t(ctx, "CORE-EXPORT-NEVER"))]
    if left:
        body.append('<p class="warn">{}</p>'.format(_t(ctx, "CORE-EXPORT-LEFT", names=", ".join(
            name_of(ctx, dotted) for dotted in left))))
    body.append('<p><a class="button-link secondary" href="{}/export">{}</a></p>'.format(_BASE, _t(ctx, "CORE-EXPORT")))
    body.append("<h2>{}</h2>".format(_t(ctx, "CORE-IMPORT-TITLE")))
    if error:
        body.append('<p class="error-card" role="alert">{}</p>'.format(_escape(error)))
    body.append('<form class="core-form" method="post" action="{}/import">{}<label for="core-payload">{}</label>'
                '<textarea id="core-payload" name="payload" rows="8" required></textarea>'
                '<button type="submit">{}</button></form>'.format(
                    _BASE, _csrf(request), _t(ctx, "CORE-IMPORT-PASTE"), _t(ctx, "CORE-IMPORT-SHOW")))
    body.append(_SCRIPT)
    return "".join(body)


def register(app: FastAPI, ctx: AdminContext) -> None:
    pending: dict[str, dict[str, Any]] = {}  # one waiting confirmation per marker

    def page(token: str, body: str, status: int = 200) -> Response:
        result = ctx.page(body, status)
        ctx.keep_session(result, token)
        return result

    def not_possible(request: Request, token: str, key: str, status: int = 409) -> Response:
        return page(token, '{}<p class="error-card" role="alert">{}</p>'.format(_back(ctx), _t(ctx, key)), status)

    def apply(principal: str, changes: Mapping[str, Any], action: str) -> bool:
        path = _store(ctx)
        if path is None:
            return False
        core_options.write(path, dict(changes))
        if _LIVE in changes:  # shown beside the switch
            _live_file(path).write_text(json.dumps(
                {"by": principal, "at": datetime.datetime.now().strftime("%d %b %Y %H:%M")}), encoding="utf-8")
        for dotted, value in changes.items():
            ctx.auth.audit_admin_action(principal, "core_setting_reset" if value is None else action, dotted)
        return True

    def ask(request: Request, principal: str, changes: dict[str, Any], back: str, skipped: int | None = None) -> str:
        """The page before a change that needs a second yes. `skipped` is given for an import."""
        while len(pending) >= _PENDING_MOST:
            pending.pop(next(iter(pending)))
        marker = secrets.token_urlsafe(24)
        pending[marker] = {"principal": principal, "changes": changes, "back": back, "import": skipped is not None,
                           "old": {dotted: _value_of(ctx, dotted) for dotted in changes}}
        guarded = {dotted: value for dotted, value in changes.items() if protected(dotted)}
        plain = {dotted: value for dotted, value in changes.items() if dotted not in guarded}
        imported = skipped is not None
        query, fragment = ("", "") if imported else spot(next(iter(guarded), ""))
        body = [_back(ctx, back + ("?" + query + fragment if query else ""), "CORE-CANCEL"), "<h1>{}</h1>".format(_t(ctx, "CORE-IMPORT-TITLE" if imported else "CORE-CONFIRM-TITLE"))]
        if skipped:
            body.append('<p class="notice">{}</p>'.format(_t(ctx, "CORE-IMPORT-SKIPPED", count=skipped)))
        if not changes:
            body.append("<p>{}</p>".format(_t(ctx, "CORE-IMPORT-SAME")))
            return "".join(body)
        body.append('<form class="core-form" method="post" action="{}/confirm">{}{}'.format(
            _BASE, _csrf(request), _hidden("marker", marker)))
        if imported and plain:
            body.append(_change_list(ctx, plain))
        if imported and guarded:
            body.append('<section class="card"><h2>{}</h2><p class="warn">{}</p>{}'
                        '<label class="check"><input type="checkbox" name="protected_too" value="on"> {}</label></section>'.format(
                            _t(ctx, "CORE-IMPORT-PROTECTED"), _t(ctx, "CORE-PROTECTED-WARNING"), _change_list(ctx, guarded),
                            _t(ctx, "CORE-IMPORT-PROTECTED-TICK")))
        if not imported:
            body.append('<p class="warn">{}</p>{}'.format(_t(ctx, "CORE-PROTECTED-WARNING"), _change_list(ctx, changes)))
            if _LIVE in changes:  # what the yes means, in plain words
                body.append('<p>{}</p>{}'.format(_escape(texts()["settings"][_LIVE][1]), _live_lines(ctx)))
        body.append('<button type="submit">{}</button></form>'.format(
            _t(ctx, "CORE-IMPORT-CONFIRM" if imported else "CORE-CONFIRM")))
        body.append(_SCRIPT)
        return "".join(body)

    async def change(request: Request, principal: str, token: str, changes: dict[str, Any], back: str) -> Response:
        """Save at once, or ask first when a protecting setting is among the changes."""
        if any(protected(dotted) for dotted in changes):
            return page(token, await run_in_threadpool(ask, request, principal, changes, back))
        if changes and not await run_in_threadpool(apply, principal, changes, "core_setting_save"):
            return not_possible(request, token, "CORE-NO-FILE")
        return done(ctx, token, back + ("?saved=1" if changes else ""))

    def get(route: str, render: Any) -> None:
        async def shown_page(request: Request) -> Response:
            checked = await guard(ctx, request, post=False)
            if isinstance(checked, Response):
                return checked
            _principal, token, _data = checked
            return page(token, await run_in_threadpool(render, ctx, request))

        app.get(route)(shown_page)

    get(_BASE, start_page)
    get(_BASE + "/instructions", instructions_page)
    get(_BASE + "/file", file_page)

    @app.get(_BASE + "/group/{group}")
    async def core_group(request: Request, group: str) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        if group not in GROUPS:
            return not_possible(request, token, "CORE-NO-PAGE", 404)
        return page(token, await run_in_threadpool(group_page, ctx, request, group))

    @app.post(_BASE + "/group/{group}")
    async def core_group_save(request: Request, group: str) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        if group not in GROUPS:
            return not_possible(request, token, "CORE-NO-PAGE", 404)
        changes, errors = await run_in_threadpool(read_form, ctx, group, data)
        if errors:  # nothing is saved, the form comes back as typed
            return page(token, await run_in_threadpool(group_page, ctx, request, group, errors, data), 400)
        return await change(request, principal, token, changes, f"{_BASE}/group/{group}")

    @app.post(_BASE + "/reset")
    async def core_reset(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        dotted = data.get("name", "")
        rule = core_options.rules().get(dotted)
        if rule is not None:
            back = f"{_BASE}/group/{group_of(rule)}"
        elif dotted.startswith("prompts.") and dotted[8:] in core_options.PROMPTS:
            back = _BASE + "/instructions"
        else:
            return not_possible(request, token, "CORE-NO-PAGE", 400)
        return await change(request, principal, token, {dotted: None}, back)

    @app.post(_BASE + "/instructions")
    async def core_instructions_save(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        changes: dict[str, Any] = {}
        for key in core_options.PROMPTS:
            text = data.get("v:" + key)
            if text is None:
                continue
            text = text.replace("\r\n", "\n").strip()
            if text == _prompt(ctx, key).replace("\r\n", "\n"):
                continue
            if not core_options.prompt_allowed(key, text):
                error = _plain(ctx, "CORE-PROMPT-REFUSED", name=name_of(ctx, "prompts." + key))
                return page(token, await run_in_threadpool(instructions_page, ctx, request, error, data), 400)
            changes["prompts." + key] = text
        return await change(request, principal, token, changes, _BASE + "/instructions")

    @app.get(_BASE + "/export")
    async def core_export(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _data = checked
        clean, _left = await run_in_threadpool(export_values, ctx)
        result = Response(json.dumps(clean, ensure_ascii=False, indent=2, sort_keys=True), media_type="application/json",
                          headers={"Content-Disposition": 'attachment; filename="core-settings.json"'})
        ctx.keep_session(result, token)
        return result

    @app.post(_BASE + "/import")
    async def core_import(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        try:
            incoming = json.loads(data.get("payload", ""))
        except (ValueError, RecursionError):
            incoming = None
        values, skipped, refused_name = read_import(incoming)
        if refused_name:
            error = (_plain(ctx, "CORE-IMPORT-BROKEN") if refused_name == "?" else
                     _plain(ctx, "CORE-IMPORT-BAD-VALUE", name=name_of(ctx, refused_name)))
            return page(token, await run_in_threadpool(file_page, ctx, request, error), 400)
        changes = {dotted: value for dotted, value in values.items()
                   if value != (_prompt(ctx, dotted[8:]) if dotted.startswith("prompts.") else _value_of(ctx, dotted))}
        return page(token, await run_in_threadpool(ask, request, principal, changes, _BASE + "/file", skipped))

    @app.post(_BASE + "/confirm")
    async def core_confirm(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        waiting = pending.pop(data.get("marker", ""), None)
        if waiting is None or waiting["principal"] != principal or any(
                _value_of(ctx, dotted) != old for dotted, old in waiting["old"].items()):
            return not_possible(request, token, "CORE-STALE")
        changes = waiting["changes"]
        if waiting["import"] and data.get("protected_too") != "on":
            changes = {dotted: value for dotted, value in changes.items() if not protected(dotted)}
        action = "core_settings_import" if waiting["import"] else "core_setting_save"
        if changes and not await run_in_threadpool(apply, principal, changes, action):
            return not_possible(request, token, "CORE-NO-FILE")
        query, fragment = ("", "") if waiting["import"] else spot(next(
            (dotted for dotted in waiting["changes"] if protected(dotted)), ""))
        return done(ctx, token, waiting["back"] + "?saved=1" + ("&" + query + fragment if query else ""))
