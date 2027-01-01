"""Admin pages (WO-APP8 A3, A4): users and rights; "Confirm data" (the open source review, confirmed with one button). Only administrators, only from this computer (loopback address).

Every route, GET and POST, runs the same guard in this order: this computer -> signed in (else the sign-in page) -> for a POST
the body size, same origin and CSRF token -> administrator role. Every change writes one audit row (`AuthStore.audit_admin_action`:
the signed-in admin, the action and the user or role it changed; never a password). All texts are catalogue ids (proposal file);
plain HTML with labels, no template or CSS of its own. Existing parts only: AuthStore (users, roles, rights, last-admin guard),
csv_import (CSV user preview), the active knowledge layer (`app_main.AdminKnowledge`) for the rights boxes.
"""
from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import build_prompts
from autorag.engine import build_run
from autorag.engine import business_figures as bf
from autorag.engine import finished_layer
from autorag.engine import knowledge_build as kb
from autorag.engine import layer_publish
from autorag.engine.knowledge_store import StoreRefusedError
from autorag.engine.ai_path import admin_choice, save_choices, setting_entry
from autorag.engine import value_store
from autorag.engine.auth_session import AuthError
from autorag.ui import columns_view, links_view, sources_view
from autorag.ui.csv_import import preview_users_csv
from autorag.ui.server import _error_response, _escape, _post_is_same_origin, _request_form, _text, _ui_setting, _local_time, step_states

_BOX = "r:"  # a rights check box: name "r:<ACL path>" (unique names: the form reader refuses repeated keys)
_SHOWN = "s:"  # hidden: one table the rights form showed
_ASKED = "t:"  # hidden: one table the "all data is there" button names, with its mark
_LIMIT_KEY = "max_admin_body_bytes"
_CSV_KEYS = ("UI-CSV-SIZE", "UI-CSV-HEADER", "UI-CSV-MALFORMED", "UI-CSV-ROWS", "UI-CSV-COLUMNS", "UI-CSV-FORMULA",
             "UI-CSV-USER-ROLE", "UI-CSV-DUPLICATE", "UI-CSV-PASSWORD")


@dataclass
class AdminContext:
    """What server.create_app hands over (its own helpers, so sessions and headers work exactly as on the other pages)."""

    config: Any
    auth: Any  # AuthStore
    sessions: Any
    identity: Callable[[Request], tuple[str, str]]  # (principal, refreshed token); raises AuthError when not signed in
    page: Callable[[str, int], HTMLResponse]  # body -> full page with the shell and the security headers
    keep_session: Callable[[Response, str], None]  # sets the refreshed session and its CSRF cookie
    this_computer: Callable[[Request], bool]
    knowledge: Any = None  # app_main.AdminKnowledge, or None when no source is configured
    update: Any = None  # app_update.AppUpdateService, or None when no source is configured
    sources: Any = None  # sources_pages.SourcesController
    model: Any = None  # app_model.AppModelService
    step_state_provider: Callable[[], list[dict[str, Any]]] | None = None
    publish_state: Any = None


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


def _hidden(name: str, value: str) -> str:
    return '<input type="hidden" name="{}" value="{}">'.format(_escape(name), _escape(value))


def form(ctx: AdminContext, request: Request, action: str, inner: str, button: str, *, quiet: bool = False) -> str:
    """One POST form with the CSRF token of this session. `quiet`: not the page's one red button."""
    return '<form method="post" action="{}">{}{}<button type="submit"{}>{}</button></form>'.format(
        _escape(action), _hidden("csrf_token", request.cookies.get("csrf", "")), inner,
        ' class="secondary"' if quiet else "", _t(ctx, button))


def field(ctx: AdminContext, name: str, label: str, kind: str = "text", autocomplete: str = "off") -> str:
    ident = "admin-" + name
    return '<label for="{}">{}</label><input id="{}" name="{}" type="{}" autocomplete="{}" required>'.format(
        ident, _t(ctx, label), ident, _escape(name), kind, autocomplete)


async def guard(ctx: AdminContext, request: Request, post: bool,
                limit_key: str = "") -> tuple[str, str, dict[str, str]] | Response:
    """(admin, token, form) or the refusal: another computer 403; not signed in -> sign-in page; POST: too large 413, wrong
    origin or CSRF 403; not an administrator 403."""
    if not ctx.this_computer(request):
        return _error_response(ctx.config, request, "UI-REQUEST-REFUSED", 403)
    try:
        principal, token = ctx.identity(request)
    except AuthError:
        return RedirectResponse("/login", status_code=303)
    data: dict[str, str] = {}
    if post:
        found = await _request_form(request, ctx.config, limit_key or _LIMIT_KEY)
        if found is None:
            return _error_response(ctx.config, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, found, ctx.sessions):
            return _error_response(ctx.config, request, "UI-REQUEST-REFUSED", 403)
        data = found
    if not await run_in_threadpool(ctx.auth.is_admin, principal):
        return _error_response(ctx.config, request, "UI-ADMIN-ONLY", 403)
    return principal, token, data


def done(ctx: AdminContext, token: str, target: str) -> Response:
    result = RedirectResponse(target, status_code=303)
    ctx.keep_session(result, token)
    return result


def refused(ctx: AdminContext, request: Request, token: str, key: str, status: int) -> Response:
    result = _error_response(ctx.config, request, key, status)
    ctx.keep_session(result, token)
    return result


def _users_body(ctx: AdminContext, request: Request) -> str:
    _epoch, users, rules = ctx.auth.policy_snapshot()
    roles = ctx.auth.role_names()
    current_admin, _token = ctx.identity(request)
    rows = "".join('<tr{}><td>{}</td><td>{}</td><td>{}</td></tr>'.format(
        ' id="my-account"' if user == current_admin else "", _escape(user), _escape(", ".join(user_roles)),
        _t(ctx, "UI-ADMIN-ACTIVE" if active else "UI-ADMIN-BLOCKED")) for user, active, user_roles in users)
    table = "<table><thead><tr><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>".format(
        _t(ctx, "UI-USERNAME"), _t(ctx, "UI-ROLE"), _t(ctx, "UI-ADMIN-STATE"), rows)
    options = "".join('<option value="{0}">{0}</option>'.format(_escape(role)) for role in roles)
    role_select = '<label for="admin-role">{}</label><select id="admin-role" name="role" required>{}</select>'.format(
        _t(ctx, "UI-ROLE"), options)
    create = form(ctx, request, "/admin/users/create", field(ctx, "username", "UI-USERNAME") + role_select +
                  field(ctx, "temporary_password", "UI-ADMIN-TEMP-PASSWORD", "password", "new-password"), "UI-ADMIN-CREATE-USER")
    reset = form(ctx, request, "/admin/users/reset", field(ctx, "username", "UI-USERNAME") +
                 field(ctx, "temporary_password", "UI-ADMIN-TEMP-PASSWORD", "password", "new-password"), "UI-ADMIN-RESET", quiet=True)
    block = form(ctx, request, "/admin/users/block", field(ctx, "username", "UI-USERNAME"), "UI-ADMIN-BLOCK", quiet=True)
    csv_form = form(ctx, request, "/admin/users/import", '<label for="admin-csv">{}</label><textarea id="admin-csv" name="csv" '
                    'required></textarea>'.format(_t(ctx, "UI-CSV-HEADER")), "UI-ADMIN-IMPORT", quiet=True)
    new_role = form(ctx, request, "/admin/roles/create", field(ctx, "role", "UI-ROLE"), "UI-ADMIN-CREATE-ROLE", quiet=True)
    resources = _resources(ctx)
    allowed = {(role, res) for role, res, effect in rules if effect == "allow"}
    source_id, tables = _source_tables(ctx, resources)
    rights = []
    others = _pdfs(ctx)  # a box like a table's, but not one of "all tables": without it no role can be given the files
    for index, role in enumerate(roles):
        whole = (role, source_id) in allowed  # an older right on the whole source: every table is ticked; saving keeps the tables only
        shown = "".join(_hidden(_SHOWN + path, "1") for path, _label in tables)  # "all tables" means these
        boxes = "".join(
            '<p><label class="check" for="box-{0}-{1}"><input id="box-{0}-{1}" type="checkbox" name="{2}"{3}>{4}</label></p>'.format(
                index, number, _escape(_BOX + path), " checked" if (whole and number < len(tables)) or (role, path) in allowed else "", _escape(label))
            for number, (path, label) in enumerate(tables + others))
        each = "".join('<button class="secondary" name="grant_table" value="{}">{}</button>'.format(
            _escape(path), _escape(_text(ctx.config, "UI-ADMIN-ALLOW-TABLE", table=label))) for path, label in tables)
        everything = '<p><button name="all_source" value="{}">{}</button></p>'.format(
            _escape(source_id), _t(ctx, "UI-ADMIN-ALL-SOURCE")) if tables else ""
        folded = '<details><summary>{}</summary><div class="button-row">{}</div></details>'.format(
            _t(ctx, "UI-ADMIN-ONE-TABLE"), each) if tables else ""
        hidden = _hidden("csrf_token", request.cookies.get("csrf", "")) + _hidden("role", role) + shown
        # Save is first (the one a press of Enter takes) and the only one marked submit: the test tools press that one
        seen = sum(1 for path, _label in tables if whole or (role, path) in allowed)
        rights.append('<details class="role"><summary>{}</summary><form method="post" action="/admin/rights">{}{}<p>'
                      '<button type="submit">{}</button></p>{}{}</form></details>'.format(
                          _t(ctx, "UI-ADMIN-ROLE-SUMMARY", role=role, seen=seen, total=len(tables)), hidden, boxes,
                          _t(ctx, "UI-SAVE"), everything, folded))
    no_data = "" if tables else "<p>{}</p>".format(_t(ctx, "UI-ADMIN-NO-DATA"))
    rights_note = "<p>{}</p>".format(_t(ctx, "UI-ADMIN-RIGHTS-HIDDEN")) + _new_tables(ctx, source_id, tables, rules) if tables else ""
    head = "<h1>{}</h1>{}{}<h2>{}</h2>{}{}{}".format(_t(ctx, "UI-ADMIN-USERS"), _new_since(ctx, request), table, _t(ctx, "UI-ADMIN-RIGHTS"),
                                                   rights_note, no_data, "".join(rights))
    return head + "<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}".format(  # a user needs a role
        _t(ctx, "UI-ADMIN-CREATE-ROLE"), new_role, _t(ctx, "UI-ADMIN-CREATE-USER"), create, _t(ctx, "UI-ADMIN-RESET"), reset,
        _t(ctx, "UI-ADMIN-BLOCK"), block, _t(ctx, "UI-ADMIN-IMPORT"), csv_form)


def _new_since(ctx: AdminContext, request: Request) -> str:
    """"N tables are new since you opened this page": the last press did not include them."""
    text = request.query_params.get("new", "")
    if not (text.isascii() and text.isdigit() and 0 < int(text) < 1_000_000):
        return ""
    key = "UI-NEW-SINCE-ONE" if int(text) == 1 else "UI-NEW-SINCE"
    return '<p class="notice" role="status">{}</p>'.format(_escape(_text(ctx.config, key, count=int(text))))


def _source_tables(ctx: AdminContext, resources: list[tuple[str, str]]) -> tuple[str, list[tuple[str, str]]]:
    """The connected source and its tables as (ACL path, label): never the source itself, a right on it would include every table
    that a later update adds."""
    source_id = str(getattr(ctx.knowledge, "source_id", "")) if ctx.knowledge is not None else ""
    return source_id, [(path, label) for path, label in resources if path.startswith(source_id + "/")]


def _new_tables(ctx: AdminContext, source_id: str, tables: list[tuple[str, str]], rules: list[tuple[str, str, str]]) -> str:
    """Tables that were not there when rights were last saved and that no role may see."""
    seen = ctx.auth.tables_seen(source_id)
    if seen is None:
        return ""
    ruled = {path for _role, path, effect in rules if effect == "allow"}
    new = [label for path, label in tables if path not in seen and path not in ruled and source_id not in ruled]
    if not new:
        return ""
    key = "UI-ADMIN-NEW-TABLE" if len(new) == 1 else "UI-ADMIN-NEW-TABLES"
    return '<p class="notice">{}</p>'.format(_escape(_text(ctx.config, key, count=len(new), names=", ".join(new))))


def _first_user_form(ctx: AdminContext, request: Request, admin: str) -> str:
    """While nobody but administrators exists: one form for one user, every table of the data already marked, and in one
    line what that user will see. Nothing is given that the page does not show."""
    users = ctx.auth.policy_snapshot()[1]
    resources = _first_user_resources(ctx)
    if not resources or any(active and not ctx.auth.is_admin(user) for user, active, _roles in users):
        return ""
    boxes = "".join('<label class="check"><input type="checkbox" name="table:{}" value="1" checked><span>{}</span></label>'.format(
        _escape(path), _escape(label)) for path, label in resources)
    inner = ('{}{}<label for="admin-first-role">{}</label><input id="admin-first-role" name="role" value="{}" required>'
             '<fieldset><legend>{}</legend><p>{}</p>{}</fieldset>'
             '<label class="check"><input type="checkbox" name="me" value="1" checked><span>{}</span></label>').format(
        field(ctx, "username", "UI-USERNAME"),
        field(ctx, "temporary_password", "UI-ADMIN-TEMP-PASSWORD", "password", "new-password"),
        _t(ctx, "UI-ROLE"), _t(ctx, "UI-FIRST-USER-ROLE"), _t(ctx, "UI-FIRST-USER-SEES-HEADING"),
        _t(ctx, "UI-FIRST-USER-SEES", tables=", ".join(label for _path, label in resources)), boxes,
        _t(ctx, "UI-FIRST-USER-ME", name=admin))
    return '<section id="first-user"><h2>{}</h2>{}</section>'.format(
        _t(ctx, "UI-FIRST-USER-HEADING"), form(ctx, request, "/admin/users/first", inner, "UI-ADMIN-CREATE-USER"))


def _first_user_resources(ctx: AdminContext) -> list[tuple[str, str]]:
    """Each table by its own box, then the PDF source. Never the data source itself: a right on it would give every table,
    also an unticked one and one a later update adds."""
    return _source_tables(ctx, _resources(ctx))[1] + _pdfs(ctx)


def _resources(ctx: AdminContext) -> list[tuple[str, str]]:
    """Everything a role can be given: the tables of the data source, then the PDF source."""
    tables = ctx.knowledge.resources() if ctx.knowledge is not None else []
    return list(tables) + _pdfs(ctx)


def _pdfs(ctx: AdminContext) -> list[tuple[str, str]]:
    pdfs = getattr(ctx.sources, "pdf_resources", None)
    return list(pdfs()) if callable(pdfs) else []


def rights_notice(ctx: AdminContext) -> str:
    """One sentence with a link while an active user (the administrator too) has no right on any table yet."""
    if ctx.knowledge is None:
        return ""
    paths = [path for path, _label in ctx.knowledge.resources()]
    if len(paths) < 2 or all(ctx.knowledge.may_see_any(user, paths) for user, active, _roles in ctx.auth.policy_snapshot()[1] if active):
        return ""
    return '<p class="notice">{} <a href="/admin/users">{}</a></p>'.format(_t(ctx, "UI-NO-TABLE-RIGHTS"), _t(ctx, "UI-ADMIN-USERS"))


def _columns_body(ctx: AdminContext, request: Request, principal: str) -> str:
    """The Columns part: the rights sentence, then one fold per table with one choice per column."""
    data = ctx.knowledge.columns(principal)
    service = ctx.config
    params = request.query_params
    notice = '<p class="notice">{}</p>'.format(_t(ctx, "UI-PACK-NOT-FITTING")) if data["pack_dropped"] else ""
    time_types, group_types = _types(ctx)
    return notice + rights_notice(ctx) + columns_view.columns_section(
        data, lambda key, **values: _text(service, key, **values), _hidden("csrf_token", request.cookies.get("csrf", "")),
        time_types=time_types, group_types=group_types,
        search_from=int(service.engine_setting("generated_measures", "search_from")), search=params.get("q", ""),
        saved=params.get("saved", ""))


def _all_box(ctx: AdminContext, request: Request, detail_rows: list[str] | None = None) -> str:
    """The top of the page: what is recommended in one sentence, one button for it, and every item of it by name (folded)."""
    if not ctx.knowledge.resources():
        return ""
    offered = ctx.knowledge.recommendation()
    say = lambda key, **values: _escape(_text(ctx.config, key, **values))  # noqa: E731
    counts = {name: len(offered[name]) for name in ("columns", "links", "ways")}
    total = sum(counts.values())
    if not total:
        return '<div class="card"><h2>{}</h2><p>{}</p></div>'.format(say("UI-RECOMMEND-HEADING"), say("UI-RECOMMEND-NONE"))
    tables: dict[str, list[str]] = {}
    for table, name, choice, column_type in offered["columns"]:
        kind = columns_view.value_kind(column_type, *_types(ctx))
        tables.setdefault(table, []).append("{}: {}".format(
            _escape(name), say(columns_view.choice_key(choice, kind))))
    named = "".join("<h3>{}</h3><ul>{}</ul>".format(
        _escape(links_view.words(table)), "".join("<li>{}</li>".format(line) for line in lines))
        for table, lines in tables.items())
    if offered["links"]:
        named += "<h3>{}</h3><ul>{}</ul>".format(say("UI-LINKS-HEADING"), "".join(
            "<li>{}</li>".format(links_view.line(row, say, lambda key, **values: _text(ctx.config, key, **values)))
            for row in offered["links"]))
    if offered["ways"]:
        named += "<ul>{}</ul>".format("".join("<li>{}</li>".format(say(
            "UI-RECOMMEND-WAY", start=links_view.words(start), goal=links_view.words(goal))) for start, goal in offered["ways"]))
    generation = str(ctx.knowledge.store.active_generation())
    accept = form(ctx, request, "/admin/data/recommended",
                  _hidden("generation", generation) + _hidden("shown", offered["shown"]), "UI-COLUMNS-ALL")
    accept = accept.replace('<button type="submit">', '<button class="source-primary" type="submit">')
    if detail_rows is not None:
        detail_rows.append(named)
    details = "" if detail_rows is not None else '<details><summary>{}</summary>{}</details>'.format(
        say("UI-RECOMMEND-SEE", total=total), named)
    return ('<div class="card"><h2>{}</h2><p>{}</p>{}{}</div>').format(
        say("UI-RECOMMEND-HEADING"), say("UI-RECOMMEND-SENTENCE", total=total, **counts),
        accept, details)


def _types(ctx: AdminContext) -> tuple[frozenset[str], frozenset[str]]:
    """(time types, group types) of the answer model settings."""
    return tuple(frozenset(str(x).lower() for x in ctx.config.engine_setting("answer_model", key))
                 for key in ("time_types", "dimension_types"))


def _saved_notice(ctx: AdminContext, request: Request, principal: str) -> str:
    """What the last click saved, said at the top of the page."""
    params = request.query_params
    if params.get("all", "").isdigit():
        return '<p class="notice" role="status">{}</p>'.format(_t(ctx, "UI-COLUMNS-SAVED-ALL", count=params["all"]))
    if params.get("link") == "1":
        return '<p class="notice" role="status">{}</p>'.format(_t(ctx, "UI-LINKS-SAVED"))
    for _table, entries in ctx.knowledge.columns(principal)["tables"]:  # only a subject the page lists is ever said back
        for entry in entries:
            proposal = entry["proposal"]
            if params.get("saved") == proposal.subject and entry["choice"]:
                kind = columns_view.value_kind(entry["type"], *_types(ctx))
                return '<p class="notice" role="status">{}</p>'.format(_t(
                    ctx, "UI-COLUMNS-SAVED", name=proposal.name,
                    choice=_text(ctx.config, "UI-COLUMNS-CHOICE-of", column=entry["choice"][len(columns_view.gm.OF):])
                    if entry["choice"].startswith(columns_view.gm.OF)
                    else _text(ctx.config, columns_view.choice_key(entry["choice"], kind, proposal.kind))))
    return ""


def _links_body(ctx: AdminContext, request: Request) -> str:
    return links_view.links_section(ctx.knowledge.links(), lambda key, **values: _text(ctx.config, key, **values),
                                    _hidden("csrf_token", request.cookies.get("csrf", "")),
                                    int(_ui_setting(ctx.config, "web", "confirm_open_items")))


def _doubtful(ctx: AdminContext, request: Request, review: dict[str, Any]) -> str:
    """Pack bindings without name, type and value evidence: each with its own button."""
    return "".join('<p class="notice">{}</p>{}'.format(
        _t(ctx, "UI-PACK-DOUBTFUL", field=name, place=place),
        form(ctx, request, "/admin/data/binding", _hidden("fingerprint", review["fingerprint"]) + _hidden("field", name),
             "UI-PACK-ACCEPT")) for name, place in review["doubtful"])


def _complete_box(ctx: AdminContext, request: Request) -> str:
    """The place the note "It is not confirmed that the data is complete" leads to. The Yes names the tables it is about."""
    state = ctx.knowledge.completeness()
    if not state:
        return ""
    drop = admin_choice(ctx.config, "complete_row_drop_percent")
    guard_ = _hidden("csrf_token", request.cookies.get("csrf", ""))
    take_back = form(ctx, request, "/admin/data/complete", _hidden("complete", ""), "UI-COMPLETE-TAKE-BACK")
    if state == "complete":
        body = "<p>{}</p>{}".format(_t(ctx, "UI-COMPLETE-YES-SAID"), take_back)
    else:
        asked = ctx.knowledge.completeness_asked()
        names = ", ".join(links_view.words(name) for name, _mark in asked["open"])
        hidden = _hidden("complete", "yes") + "".join(_hidden(_ASKED + name, mark) for name, mark in asked["open"])
        body = "<p>{}</p><p>{}</p>{}{}".format(
            _t(ctx, "UI-COMPLETE-ASK"),
            _escape(_text(ctx.config, "UI-COMPLETE-AGAIN" if asked["said"] else "UI-COMPLETE-TABLES", names=names)),
            form(ctx, request, "/admin/data/complete", hidden, "UI-COMPLETE-YES"), take_back if asked["said"] else "")
    low, high = setting_entry("complete_row_drop_percent")["range"]
    setting = ('<form method="post" action="/admin/data/complete">{}<p><label>{} <input name="drop" type="number" min="{}" '
               'max="{}" value="{}" required></label></p><button class="secondary">{}</button></form>').format(
        guard_, _t(ctx, "UI-COMPLETE-DROP"), low, high, int(drop), _t(ctx, "UI-SAVE"))
    return '<h2 id="complete">{}</h2>{}{}{}'.format(_t(ctx, "UI-COMPLETE-HEADING"), _new_since(ctx, request), body, setting)


def _layer_body(ctx: AdminContext) -> str:
    """The new way: what was published, once something was; "" otherwise."""
    base = getattr(ctx.config, "settings_file", lambda: None)()
    if base is None or not ctx.config.engine_setting("build_route", "new_build"):
        return ""
    found = finished_layer.load(base)
    if found is None:
        return ""
    said = lambda key, **values: _text(ctx.config, key, **values)  # noqa: E731
    return "".join(links_view.finished_layer_section(one, said) for one in (found, *found.get("more", ())))


class _Figures:
    """The layer in use as the list "Your business figures" works on it."""

    def __init__(self, ctx: AdminContext, served: dict[str, Any]) -> None:
        self.ctx, self.store = ctx, ctx.knowledge.store
        self.mark = str(served.get("map", ""))
        self.file = self.store.gen_dir(self.store.active_generation()) / "topic.sqlite"
        self.proposed = Path(ctx.sources.data_root) / bf.PROPOSED_FILE
        self.build = ctx.knowledge._build()  # noqa: SLF001 - the one reader of the stored layer
        self.read = bf.reader(self.file)
        self.values = bf.values_of(self.read)
        self.words = tuple(ctx.config.engine_setting("sources_admin", "excel_total_words"))

    @classmethod
    def open(cls, ctx: AdminContext) -> "_Figures | None":
        """None = nothing was published by the new Build, or the admin switched the list off."""
        if ctx.knowledge is None or ctx.sources is None or ctx.config.engine_setting(bf.SECTION, "enabled") is not True:
            return None
        store = getattr(ctx.knowledge, "store", None)
        served = layer_publish.served_record(store) if store is not None else None
        return None if served is None else cls(ctx, served)

    def say(self, key: str, **values: Any) -> str:
        return _text(self.ctx.config, key, **values)

    def compiled(self) -> list[Any]:
        return list(bf.compile_figures(self.build, bf.listed(self.store, self.proposed), self.say,
                                       total_words=self.words, values=self.values, read=self.read))

    def start(self, ai: Any) -> dict[str, Any]:
        config = self.ctx.config
        limits = {key: config.engine_setting(bf.SECTION, key) for key in (
            "sample_values", "max_definition_chars", "max_figures_per_list", "max_parts", "max_name", "max_meaning",
            "max_reply_tokens", "seconds_per_list")}
        limits["pause_seconds"] = config.engine_setting("sources_admin", "progress_poll")
        root = Path(self.ctx.sources.data_root)

        def work() -> None:
            try:
                documents = bf.documents_of(build_run.load_packages(root, config))
            except (OSError, ValueError):
                documents = []
            bf.propose_to_file(self.proposed, self.mark, self.build, documents, ai, self.say,
                               system=build_prompts.figures_instruction(), limits=limits, total_words=self.words,
                               read=self.read)

        return bf.ensure_proposals(self.proposed, self.mark, work)


def _shown_mark(spec: Any) -> str:
    return hashlib.sha256(json.dumps(spec.record(), sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _figure_row(found: _Figures, layer: Any, figure: Any) -> dict[str, Any]:
    spec, say = figure.spec, found.say
    dimensions = {d.id: d for d in found.build.model.dimensions}
    held = layer.columns.get(spec.table, {})

    def title(column: str) -> str:
        return held[column].name if column in held else column

    parts = {**{c: "add" for c in spec.add}, **{c: "subtract" for c in spec.subtract},
             **{c: "over" for c in spec.over_add}, **{c: "less" for c in spec.over_subtract}}
    columns = [(name, entry.name, parts.get(name, "none")) for name, entry in held.items()
               if entry.role != bf.gm.R_PERSONAL]
    source = (say("BF-SOURCE-DOCUMENT", name=spec.source.split(":", 1)[1]) if ":" in spec.source
              else say("BF-SOURCE-" + spec.source.upper()))
    value, month = bf.example_value(figure, found.build, found.read)
    date = figure.date_id.rsplit(".", 1)[-1] if figure.date_id else ""
    return {"id": figure.id, "shown": _shown_mark(spec), "name": figure.name, "meaning": figure.definition,
            "calculation": figure.calculation, "unit": say("BF-UNIT-" + spec.unit.upper()) if spec.unit in bf.UNITS else spec.unit,
            "unit_id": spec.unit, "date": title(date) if date else "", "date_column": date,
            "dates": [(c, title(c)) for c in figure.dates],
            "splits": list(dict.fromkeys(bf.gm.spoken(dimensions[i].column) for i in figure.split_ids)),
            "source": source, "value": value, "month": month, "state": figure.state, "question": figure.question,
            "blocked": figure.blocked, "extra": figure.extra, "alone": figure.alone, "columns": columns, "kind": spec.kind, "kinds": list(bf.KINDS),
            "units": list(bf.UNITS), "leave": spec.leave_out[0] if spec.leave_out else ("", "")}


def _figures_body(ctx: AdminContext, request: Request, ai: Any) -> tuple[str, bool]:
    """(the section, True while a figure still waits for the admin)."""
    found = _Figures.open(ctx)
    if found is None:
        return "", False
    state = found.start(ai)
    layer = bf.Layer(found.build, found.read)
    rows = [_figure_row(found, layer, figure) for figure in found.compiled()]
    view = {"rows": rows, "state": state.get("state", ""), "done": state.get("done", 0), "total": state.get("total", 0),
            "refresh": ctx.config.engine_setting("sources_admin", "progress_poll")}
    waiting = view["state"] == "running" or any(
        r["state"] == bf.WAITING and not r["blocked"] and not r["extra"] for r in rows)
    return columns_view.figures_section(view, found.say,
                                        _hidden("csrf_token", request.cookies.get("csrf", ""))), waiting


def _changed_spec(spec: Any, data: dict[str, str]) -> Any:
    """The opened line as the admin sent it."""
    parts = {key[5:]: value for key, value in data.items() if key.startswith("part:")}

    def side(wanted: str) -> tuple[str, ...]:
        return tuple(c for c, v in parts.items() if v == wanted)

    column, value = data.get("leave_column", ""), data.get("leave_value", "").strip()
    return dataclasses.replace(
        spec, name=" ".join(data.get("name", "").split()) or spec.name, meaning=" ".join(data.get("meaning", "").split()),
        kind=data.get("kind", spec.kind), unit=data.get("unit", spec.unit), date=data.get("date", spec.date),
        add=side("add"), subtract=side("subtract"), over_add=side("over"), over_subtract=side("less"),
        leave_out=((column, value),) if column and value else (), source=bf.ADMIN)


def _decide_figures(ctx: AdminContext, admin: str, action: str, data: dict[str, str]) -> tuple[str, str]:
    """("saved" or why not, what for the audit). Only what the page showed is decided."""
    found = _Figures.open(ctx)
    state = data.get("state", bf.APPROVED)
    if found is None or state not in (bf.APPROVED, bf.CLOSED, bf.WAITING):
        return "UI-ADMIN-DATA-CHANGED", ""
    records = {r.ident: r for r in bf.listed(found.store, found.proposed)}
    figures = {f.id: f for f in found.compiled()}
    if action == "all":
        shown = {key[2:]: value for key, value in data.items() if key.startswith("i:")}
    else:
        shown = {data.get("ident", ""): data.get("shown", "")}
    if not shown or any(i not in figures or _shown_mark(figures[i].spec) != mark for i, mark in shown.items()):
        return "UI-ADMIN-DATA-CHANGED", ""
    chosen = []
    for ident in shown:
        record, figure = records[ident], figures[ident]
        spec = figure.spec
        if action == "change":
            spec = _changed_spec(spec, data)
            why = bf.refusal(spec, bf.Layer(found.build, found.read), found.say, found.words, found.values)
            if why:
                return why, ""
            if not spec.date and len(figure.dates) > 1 and not bf.Layer(found.build, found.read).usual_date(spec.table):
                return found.say("BF-CHOOSE-DATE"), ""
        else:
            if state == bf.APPROVED and figure.blocked:
                return "UI-ADMIN-DATA-CHANGED", ""
            if state == bf.APPROVED and not spec.date and len(figure.dates) > 1 and data.get("date") not in figure.dates:
                return found.say("BF-CHOOSE-DATE"), ""
            if data.get("date") in figure.dates and data.get("date") != spec.date:
                spec = dataclasses.replace(spec, date=data["date"], source=bf.ADMIN)
        chosen += bf.decide([dataclasses.replace(record, spec=spec)], ident, state)
    try:
        kb.save_confirmations(found.store, bf.confirmations_of(chosen, found.build, by=admin, read=found.read))
    except StoreRefusedError:
        return "UI-ADMIN-DATA-CHANGED", ""
    return "saved", ",".join(shown)


def _data_body(ctx: AdminContext, request: Request, principal: str, ai: Any = None) -> str:
    """The open source review in simple words: each column with what it is now and what is proposed, each proposed binding, and
    one button. Names and tags only, never a value (hidden entries are left out by AdminKnowledge.review)."""
    source_state = ctx.sources.state() if ctx.sources is not None else {}
    if source_state.get("last_reading_at"):
        source_state["last_reading"] = _local_time(ctx.config, source_state["last_reading_at"])
    has_source = bool(ctx.sources and ctx.sources._connections())
    if not has_source and ctx.sources and ctx.config.engine_setting("build_route", "new_build"):
        has_source = ctx.sources.web_enabled() and bool(ctx.sources.web_addresses())  # web pages alone can be built
    store = getattr(ctx.sources, "store", None)
    has_generation = bool(store is not None and store.active_generation() is not None)
    active_id = ctx.sources.active_id() if ctx.sources is not None else ""
    choices = source_state.get("table_choices")
    has_tables = not active_id or (active_id in choices if isinstance(choices, dict) else has_generation)
    build = sources_view.build_section(source_state, lambda key, **values: _text(ctx.config, key, **values),
                                       request.cookies.get("csrf", ""),
                                       progress_poll_sec=int(ctx.config.engine_setting("sources_admin", "progress_poll")),
                                       has_source=has_source, has_generation=has_generation, has_tables=has_tables)
    if request.query_params.get("tables_saved") == "1":
        build = '<p role="status">{}</p>{}'.format(_t(ctx, "UI-SOURCE-TABLES-SAVED"), build)
    if source_state.get("state") == "running":
        return '<div class="admin-data-page">{}</div>'.format(build)
    if ctx.knowledge is None:
        return '<div class="admin-data-page">{}{}</div>'.format(build, "<p>{}</p>".format(_t(ctx, "UI-ADMIN-NO-DATA")))
    # once the new Build has asked, "Answer the questions" is the one red button: those below are quiet
    quiet = "questions" in source_state

    def page(html: str) -> str:
        if not quiet or 'id="figures"' in html:  # the figures decide: see _one_red
            return html
        head, _, rest = html.partition(build)
        return head + build + rest.replace("button-link source-primary", "button-link secondary").replace(
            ' class="source-primary"', "")

    review = ctx.knowledge.review(principal)
    offered = ctx.knowledge.recommendation()
    recommended = sum(len(offered[name]) for name in ("columns", "links", "ways"))
    undecided = "".join("<li>{}</li>".format(_escape(path) if path else _t(ctx, "UI-ADMIN-PROTECTED-COLUMN", number=number))
                        for number, path in enumerate(review["undecided"], 1))
    if undecided:  # not part of the button: these stay hidden from users and from the AI
        undecided = "<details open><summary>{} ({})</summary><p>{}</p><ul>{}</ul></details>".format(
            _t(ctx, "UI-ADMIN-DECIDE"), len(review["undecided"]), _t(ctx, "UI-ADMIN-DECIDE-WHY"), undecided)
    links = _links_body(ctx, request)
    # a link or a way under its heading, or a column still asked about: "nothing to confirm" would not be true
    asked = "<h3>" in links or columns_view.open_count(ctx.knowledge.columns(principal)) > 0
    listed = links + _columns_body(ctx, request, principal) + _complete_box(ctx, request)
    recommendation_details: list[str] = []
    details_count = len(review["columns"]) + len(review["bindings"]) + len(review["undecided"]) + len(ctx.knowledge.links()) + recommended
    figures, figures_wait = _figures_body(ctx, request, ai)
    everything = _all_box(ctx, request, recommendation_details)
    if figures_wait and not recommended:  # "nothing more is recommended" must not stand beside unconfirmed figures
        everything = ""
    head = "<h1>{}</h1>{}{}{}".format(_t(ctx, "UI-ADMIN-DATA"), _saved_notice(ctx, request, principal), figures,
                                      everything)
    details = '<details><summary>{}</summary>{}</details>'.format(
        _t(ctx, "UI-ADMIN-DETAILS", count=details_count), "".join(recommendation_details) + listed)
    doubtful = _doubtful(ctx, request, review)
    if not (review["open"] and (review["columns"] or review["bindings"])):
        waits = any(sum(columns_view.counts(entries)[:2]) for _, entries in ctx.knowledge.columns(principal)["tables"])
        nothing = "" if asked or waits or figures_wait else "<p>{}</p>".format(_t(ctx, "UI-ADMIN-DATA-NOTHING"))
        next_step = ("" if recommended else '<p><a class="button-link source-primary" href="/admin/setup/check">{}</a></p>'.format(
            _t(ctx, "UI-ADMIN-NEXT-CHECK")))
        if review["open"] and not recommended:  # nothing left to list, the proposal itself still waits for the Yes
            nothing, next_step = "", form(ctx, request, "/admin/data/confirm",
                _hidden("fingerprint", review["fingerprint"]), "UI-ADMIN-CONFIRM").replace(
                    '<button type="submit">', '<button class="source-primary" type="submit">')
        return page('<div class="admin-data-page">{}<section id="understood-review">{}{}{}{}{}{}</section></div>'.format(
            build, head, next_step, nothing, undecided, doubtful, details))
    rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(_escape(path), _t(ctx, "UI-TAG-" + now), _t(ctx, "UI-TAG-" + proposed))
                   for path, now, proposed in review["columns"])
    columns = "<details><summary>{}</summary><table><thead><tr><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}" \
        "</tbody></table></details>".format(_t(ctx, "UI-REVIEW-SHOW", count=len(review["columns"])),
                                            _t(ctx, "UI-ADMIN-COLUMN"), _t(ctx, "UI-ADMIN-NOW"), _t(ctx, "UI-ADMIN-PROPOSED"), rows)
    bindings = "".join("<li>{}</li>".format(_t(ctx, "UI-ADMIN-BINDING", field=field, place=place)) for field, place in review["bindings"])
    button = ("" if recommended else form(ctx, request, "/admin/data/confirm",
              _hidden("fingerprint", review["fingerprint"]), "UI-ADMIN-CONFIRM").replace(
                  '<button type="submit">', '<button class="source-primary" type="submit">'))
    if not recommended and not review["open"]:
        button = '<p><a class="button-link source-primary" href="/admin/setup/check">{}</a></p>'.format(
            _t(ctx, "UI-ADMIN-NEXT-CHECK"))
    return page('<div class="admin-data-page">{}<section id="understood-review">{}<p>{}</p><h2>{}</h2>{}<h2>{}</h2><ul>{}</ul>{}{}{}{}</section></div>'.format(
        build, head, _t(ctx, "UI-ADMIN-DATA-WHY"), _t(ctx, "UI-ADMIN-COLUMNS"), columns, _t(ctx, "UI-ADMIN-BINDINGS"),
        bindings, button, doubtful, undecided, details))


def _one_red(body: str) -> str:
    """Where the list of figures has the page's red button, every other button of the page is quiet."""
    start = body.find('<section id="figures">')
    end = body.find("</section>", start) + len("</section>")
    if start < 0 or "source-primary" not in body[start:end]:
        return body

    def quiet(part: str) -> str:
        return (part.replace("button-link source-primary", "button-link secondary").replace(' class="source-primary"', "")
                .replace('class="button-link"', 'class="button-link secondary"')
                .replace('<button type="submit">', '<button type="submit" class="secondary">')
                .replace("<button>", '<button class="secondary">'))
    return quiet(body[:start]) + body[start:end] + quiet(body[end:])


def _csv_users(ctx: AdminContext, text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """(username, role, temporary password) of a CSV the preview accepted, else the refusal texts (line and reason)."""
    catalog = {key: _text(ctx.config, key) for key in _CSV_KEYS}
    existing = [user for user, _active, _roles in ctx.auth.policy_snapshot()[1]]
    preview = preview_users_csv(text, max_bytes=int(_ui_setting(ctx.config, "web", "csv_max_bytes")),
                                max_rows=int(_ui_setting(ctx.config, "web", "csv_max_rows")),
                                min_password_length=int(ctx.auth.cfg.get("auth.min_password_length")),
                                allowed_roles=ctx.auth.role_names(), existing_usernames=existing, catalog=catalog)
    if preview["rejected"] or not preview["accepted"]:
        return [], [str(item["reason"]) for item in preview["rejected"]] or [catalog["UI-CSV-HEADER"]]
    rows = {line: row for line, row in _lines(text)}
    return [(item["username"], item["role"], rows[item["line"]][2]) for item in preview["accepted"]], []


def _lines(text: str) -> list[tuple[int, list[str]]]:
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    next(reader, None)
    return [(reader.line_num, row) for row in reader]


def register(app: FastAPI, ctx: AdminContext) -> None:
    """Adds the admin routes to the app made by server.create_app."""

    def setup_home() -> str:
        steps = (("UI-SETUP-MODEL", "/admin/model"), ("UI-SETUP-DATA", "/admin/sources"),
                 ("UI-SETUP-BUILD", "/admin/data"), ("w2.screen.step_check", "/admin/setup/check"),
                 ("UI-SETUP-UPDATE", "/admin/update"), ("w2.screen.step_publish", "/admin/setup/publish"))
        descriptions = ("w2.screen.card.model", "w2.screen.card.data", "w2.screen.card.build",
                        "w2.screen.card.check", "w2.screen.card.update", "w2.screen.card.publish")
        labels = {"open": "w2.screen.state.open", "locked": "w2.screen.state.locked",
                  "working": "w2.screen.state.working", "done": "w2.screen.state.done",
                  "problem": "w2.screen.state.problem"}
        states = ctx.step_state_provider() if callable(ctx.step_state_provider) else step_states({})
        first_open = next((state for state in states if state["state"] != "done"), None)
        cards = "".join(_setup_card(ctx, key, href, description, state, first_open, labels)
                        for (key, href), description, state in zip(steps, descriptions, states))
        from autorag.ui import build_settings_pages
        understood = '<p><a href="/admin/understood">{}</a></p><p><a href="/admin/core-settings">{}</a></p>{}'.format(
            _t(ctx, "UI-UNDERSTOOD-TITLE"), _t(ctx, "CORE-HOME-LINK"), build_settings_pages.damage_notice(ctx))
        works = '<p class="works" role="status">{}</p>'.format(_t(ctx, "w2.screen.it_works")) \
            if any(state["state"] == "done" for state in states) else ""
        return '<h1>{}</h1>{}<ol class="setup-cards">{}</ol>{}'.format(
            _t(ctx, "w2.screen.setup_title"), works, cards, understood)

    def _setup_card(ctx: AdminContext, key: str, href: str | None, description: str, state: dict[str, Any],
                    first_open: dict[str, Any] | None, labels: dict[str, str]) -> str:
        step = _t(ctx, key)
        number = state["number"]
        locked = state["state"] == "locked"
        lock_note = (_t(ctx, "w2.screen.first_finish", number=first_open["number"])
                     if locked and first_open is not None else "")
        if locked or href is None:
            action = '<button type="button" class="secondary" disabled>{}</button>'.format(step)
        elif state["state"] == "open" and first_open is state:
            action = '<a class="button-link" href="{}">{}</a>'.format(_escape(href), step)
        else:
            action = '<a class="button-link secondary" href="{}">{}</a>'.format(_escape(href), step)
        return ('<li class="card setup-step {}"><h2>{}. {} <span class="mark {}" data-state="{}">{}</span></h2>'
                '<p>{}</p>{}<p class="setup-action">{}</p></li>').format(
                    state["state"], number, step, state["state"], state["state"], _t(ctx, labels[state["state"]]),
                    _t(ctx, description), '<p class="setup-lock">{}</p>'.format(lock_note) if lock_note else "", action)

    @app.get("/admin")
    async def admin_home(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _ = checked
        body = await run_in_threadpool(setup_home)
        if ctx.update is not None:
            snapshot = await run_in_threadpool(ctx.update.snapshot)
            failed = snapshot.get("failed")
            from autorag.ui.update_pages import _date_time, changes_notice, structure_button  # late: that module imports this one

            if failed is not None:
                from autorag.engine.app_update import classify_update_action, classify_update_failure

                reason_id = classify_update_failure(failed.failure_kind, failed.message_id)
                reason = _text(ctx.config, reason_id, error_id=failed.message_id or "MSG-REF-04",
                               items=", ".join(failed.changed_items))
                action = _text(ctx.config, classify_update_action(failed.failure_kind, failed.message_id),
                               error_id=failed.message_id or "MSG-REF-04")
                source_name = next((str(entry.get("name") or entry.get("id"))
                                    for entry in (ctx.config.load().get("sources.sql_connections") or ())
                                    if isinstance(entry, dict) and str(entry.get("id") or "") == failed.source_id),
                                   _text(ctx.config, "UI-ADMIN-UPDATE-SOURCE-GENERIC"))
                valid_at = snapshot.get("active_data", {}).get("read_at")
                body += '<p class="error-card"><a href="/admin/update">{}</a></p>'.format(_t(ctx, "UI-ADMIN-UPDATE-FAILED",
                       source=source_name,
                       valid_at=_date_time(ctx, valid_at) if valid_at else _text(ctx.config, "UI-ADMIN-UPDATE-UNKNOWN-TIME"),
                       next_run=_date_time(ctx, snapshot["next_run"]), reason=reason, next_step=action))

            if failed is not None:
                body += structure_button(ctx, failed)
            body += changes_notice(ctx, request, snapshot.get("changes") or ())
        if getattr(ctx.update, "store", None) is not None and value_store.waiting(ctx.update.store):
            body += '<p class="error-card">{}</p>'.format(_t(ctx, "UI-ADMIN-VALUES-NOT-REMOVED"))
        result = ctx.page(body, 200)
        ctx.keep_session(result, token)
        return result

    from autorag.ui import sources_pages
    sources_pages.register(app, ctx, ctx.sources)

    @app.get("/admin/users")
    async def admin_users(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        principal, token, _ = checked
        body = await run_in_threadpool(_users_body, ctx, request)
        first = await run_in_threadpool(_first_user_form, ctx, request, principal)
        if first:  # its button is the red one; the full forms stay below it
            head, mark, rest = body.partition("</h1>")
            body = head + mark + first + rest.replace('<button type="submit">', '<button type="submit" class="secondary">')
        result = ctx.page(body, 200)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/users/first")
    async def admin_first_user(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        user, role, password = (data.get("username", "").strip(), data.get("role", "").strip(),
                                data.get("temporary_password", ""))
        admin_roles = [r for name, _active, roles in ctx.auth.policy_snapshot()[1] if name == admin for r in roles]
        if not user or not role or role in admin_roles or len(password) < int(ctx.auth.cfg.get("auth.min_password_length")):
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        wanted = sorted({path for path, _label in _first_user_resources(ctx)} & {k[len("table:"):] for k in data if k.startswith("table:")})
        try:
            await run_in_threadpool(ctx.auth.ensure_role, role)  # never an administrator role from this form
            await run_in_threadpool(lambda: ctx.auth.create_user(user, password, roles=(role,), must_change=True))
            if wanted:
                for name in (role, *(admin_roles if data.get("me") == "1" else ())):
                    await run_in_threadpool(ctx.auth.grant_resource, name, wanted)
        except AuthError:
            return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
        ctx.auth.audit_admin_action(admin, "user_create", user)
        ctx.auth.audit_admin_action(admin, "rights_change", role)
        return done(ctx, token, "/admin/setup/publish")

    @app.post("/admin/users/create")
    async def admin_create_user(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        user, role, password = data.get("username", "").strip(), data.get("role", ""), data.get("temporary_password", "")
        if not user or role not in ctx.auth.role_names() or len(password) < int(ctx.auth.cfg.get("auth.min_password_length")):
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        try:
            await run_in_threadpool(lambda: ctx.auth.create_user(user, password, roles=(role,), must_change=True))
        except AuthError:
            return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
        ctx.auth.audit_admin_action(admin, "user_create", user)
        return done(ctx, token, "/admin/users")

    @app.post("/admin/users/reset")
    async def admin_reset(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        user, password = data.get("username", "").strip(), data.get("temporary_password", "")
        try:
            await run_in_threadpool(lambda: ctx.auth.reset_password(user, password, must_change=True))
            await run_in_threadpool(ctx.auth.unlock_user, user)
        except AuthError:
            return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
        ctx.auth.audit_admin_action(admin, "user_reset", user)
        return done(ctx, token, "/admin/users")

    @app.post("/admin/users/block")
    async def admin_block(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        user = data.get("username", "").strip()
        try:
            await run_in_threadpool(ctx.auth.disable_user, user)  # the last active administrator: refused inside the transaction
        except AuthError:
            return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
        ctx.auth.audit_admin_action(admin, "user_block", user)
        return done(ctx, token, "/admin/users")

    @app.post("/admin/roles/create")
    async def admin_create_role(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        role = data.get("role", "").strip()
        if not role or role in ctx.auth.role_names():
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        await run_in_threadpool(ctx.auth.ensure_role, role)  # never an administrator role from this form
        ctx.auth.audit_admin_action(admin, "role_create", role)
        return done(ctx, token, "/admin/users")

    @app.post("/admin/rights")
    async def admin_rights(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        role = data.get("role", "")
        if role not in ctx.auth.role_names():
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        resources = _resources(ctx)
        offered = {path for path, _label in resources}
        wanted = {key[len(_BOX):] for key in data if key.startswith(_BOX)} & offered  # a box outside the knowledge layer: ignored
        source_id, listed = _source_tables(ctx, resources)
        tables = {path for path, _label in listed}
        shown = {key[len(_SHOWN):] for key in data if key.startswith(_SHOWN)} & tables  # what the admin saw
        unseen = 0
        if (data.get("all_source", "") == source_id and source_id) or source_id in wanted:  # the shown tables, one by one
            wanted = (wanted - {source_id}) | shown
            unseen = len(tables - shown)
        if data.get("grant_table", "") in tables:
            wanted.add(data["grant_table"])
        current = {res for r, res, effect in ctx.auth.policy_snapshot()[2] if r == role and effect == "allow"} & offered
        try:
            if wanted - current:
                await run_in_threadpool(ctx.auth.grant_resource, role, sorted(wanted - current))
            if current - wanted:
                await run_in_threadpool(ctx.auth.revoke_resource, role, sorted(current - wanted))
        except AuthError:
            return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
        await run_in_threadpool(ctx.auth.note_tables_seen, source_id, shown)  # a table not shown stays "new"
        ctx.auth.audit_admin_action(admin, "rights_change", role)
        return done(ctx, token, "/admin/users" + ("?new={}".format(unseen) if unseen else ""))

    @app.post("/admin/users/import")
    async def admin_import(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        users, problems = await run_in_threadpool(_csv_users, ctx, data.get("csv", ""))
        if problems:
            body = "<h1>{}</h1><ul>{}</ul>".format(_t(ctx, "UI-ADMIN-IMPORT"), "".join("<li>{}</li>".format(_escape(p)) for p in problems))
            result = ctx.page(body, 400)
            ctx.keep_session(result, token)
            return result
        for user, role, password in users:
            try:
                await run_in_threadpool(lambda u=user, r=role, p=password: ctx.auth.create_user(u, p, roles=(r,), must_change=True))
            except AuthError:
                return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
            ctx.auth.audit_admin_action(admin, "user_create", user)
        return done(ctx, token, "/admin/users")

    @app.get("/admin/data")
    async def admin_data(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        principal, token, _ = checked
        layer = await run_in_threadpool(_layer_body, ctx)
        # the figures of a published Build are confirmed here too: without the admin's yes no question is answered
        ai = getattr(getattr(app.state, "layer_learner", None), "_ai", None)  # the chosen AI, as the learning asks it
        body = "" if layer and ctx.knowledge is None else await run_in_threadpool(_data_body, ctx, request, principal, ai)
        body = _one_red(body + layer)
        if request.query_params.get("published") == "1":
            body = '<p class="works" role="status">{}</p>{}'.format(_t(ctx, "BUILD-REVIEW-PUBLISHED"), body)
        result = ctx.page(body, 200)
        ctx.keep_session(result, token)
        return result

    async def figures_change(request: Request, action: str) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        outcome, target = await run_in_threadpool(_decide_figures, ctx, admin, action, data)
        if outcome != "saved":
            if outcome.startswith("UI-"):
                return refused(ctx, request, token, outcome, 409)
            result = ctx.page('<p class="notice" role="alert">{}</p><p><a href="/admin/data#figures">{}</a></p>'.format(
                _t(ctx, "BF-BAD-CHANGE", why=outcome), _t(ctx, "BF-HEADING")), 409)
            ctx.keep_session(result, token)
            return result
        ctx.auth.audit_admin_action(admin, "figure_" + data.get("state", bf.APPROVED), target[:200])
        if ctx.publish_state is not None:
            ctx.publish_state.reopen("UI-PUBLISH-STEP-3")
        return done(ctx, token, "/admin/data#figures")

    @app.post("/admin/data/figures/decide")
    async def admin_figure_decide(request: Request) -> Response:
        return await figures_change(request, "decide")

    @app.post("/admin/data/figures/all")
    async def admin_figures_all(request: Request) -> Response:
        return await figures_change(request, "all")

    @app.post("/admin/data/figures/change")
    async def admin_figure_change(request: Request) -> Response:
        return await figures_change(request, "change")

    @app.post("/admin/data/confirm")
    async def admin_data_confirm(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.knowledge is None:
            return refused(ctx, request, token, "UI-ADMIN-NO-DATA", 409)
        outcome = await run_in_threadpool(ctx.knowledge.confirm, data.get("fingerprint", ""))  # the --confirm-review function
        if outcome != "confirmed":  # the proposal changed or is gone (MSG-SEC-13 / no review): nothing confirmed, read again
            return refused(ctx, request, token, "UI-ADMIN-DATA-CHANGED", 409)
        ctx.auth.audit_admin_action(admin, "data_confirm", str(ctx.knowledge.source_id))
        if ctx.publish_state is not None:
            ctx.publish_state.reopen("UI-PUBLISH-STEP-3")
        return done(ctx, token, "/admin/data")

    async def column_change(request: Request, change: Callable[[str, dict[str, str]], Any]) -> Response:
        """One change of the Columns part: guard, the change, one audit row, then the page says what was saved."""
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.knowledge is None:
            return refused(ctx, request, token, "UI-ADMIN-NO-DATA", 409)
        outcome, action, target, back = await run_in_threadpool(change, admin, data)
        if outcome != "saved":
            return refused(ctx, request, token, "UI-ADMIN-DATA-CHANGED" if outcome.startswith("MSG-") else outcome, 409)
        target = target or str(ctx.knowledge.source_id)
        ctx.auth.audit_admin_action(admin, action, target)
        if ctx.publish_state is not None:
            ctx.publish_state.reopen("UI-PUBLISH-STEP-3")
        return done(ctx, token, back)

    def one_column(admin: str, data: dict[str, str]) -> tuple[str, str, str, str]:
        subject, choice = data.get("subject", ""), data.get("choice", "")
        outcome = ctx.knowledge.choose(subject, choice, by=admin, name=data.get("name", ""),
                                       words=tuple(data.get("words", "").split(",")), time_column=data.get("time_column", ""))
        return outcome, "column_" + choice, subject, "/admin/data?saved={}#saved".format(quote(subject, safe=""))

    def all_recommended(admin: str, data: dict[str, str]) -> tuple[str, str, str, str]:
        found = ctx.knowledge.accept_all(data.get("generation", ""), data.get("shown", ""), by=admin)
        ok = isinstance(found, int)
        return ("saved" if ok else found), "column_recommended", str(ctx.knowledge.source_id), "/admin/data?all={}".format(found)

    def one_binding(admin: str, data: dict[str, str]) -> tuple[str, str, str, str]:
        outcome = ctx.knowledge.accept_binding(data.get("fingerprint", ""), data.get("field", ""))
        return ("saved" if outcome == "confirmed" else outcome), "data_binding", data.get("field", ""), "/admin/data"

    @app.post("/admin/data/column")
    async def admin_data_column(request: Request) -> Response:
        return await column_change(request, one_column)

    @app.post("/admin/data/recommended")
    async def admin_data_recommended(request: Request) -> Response:
        return await column_change(request, all_recommended)

    def one_link(admin: str, data: dict[str, str]) -> tuple[str, str, str, str]:
        reference, choice = data.get("reference", ""), data.get("choice", "")
        outcome = ctx.knowledge.choose_link(reference, choice, data.get("generation", ""))
        return outcome, "link_" + choice, reference, "/admin/data?link=1#links"

    def one_way(admin: str, data: dict[str, str]) -> tuple[str, str, str, str]:
        subject = data.get("subject", "")
        outcome = ctx.knowledge.choose_way(subject, data.get("choice", ""), data.get("generation", ""))
        return outcome, "usual_way", subject, "/admin/data?link=1#links"

    @app.post("/admin/data/link")
    async def admin_data_link(request: Request) -> Response:
        return await column_change(request, one_link)

    @app.post("/admin/data/complete")
    async def admin_data_complete(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.knowledge is None:
            return done(ctx, token, "/admin/data")
        if "drop" in data:  # when a table counts as "clearly fewer rows"
            text = data["drop"].strip()
            if not (text.isascii() and text.isdigit() and len(text) < 4 and await run_in_threadpool(
                    save_choices, ctx.config, {"complete_row_drop_percent": int(text)})):
                return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
            ctx.auth.audit_admin_action(admin, "data_complete", ctx.knowledge.source_id)
            return done(ctx, token, "/admin/data#complete")
        shown = [(key[len(_ASKED):], value) for key, value in data.items() if key.startswith(_ASKED)]
        said = await run_in_threadpool(lambda: ctx.knowledge.set_completeness(
            data.get("complete") == "yes", by=admin, shown=shown))
        if said != "saved" and not said.startswith("new:"):
            return refused(ctx, request, token, said, 409)
        ctx.auth.audit_admin_action(admin, "data_complete", ctx.knowledge.source_id)
        return done(ctx, token, "/admin/data{}#complete".format("?new=" + said[4:] if said.startswith("new:") else ""))

    @app.post("/admin/data/way")
    async def admin_data_way(request: Request) -> Response:
        return await column_change(request, one_way)

    @app.post("/admin/data/binding")
    async def admin_data_binding(request: Request) -> Response:
        return await column_change(request, one_binding)

    from autorag.ui import update_pages
    update_pages.register(app, ctx)
    from autorag.ui import setup_pages
    setup_pages.register(app, ctx)
    from autorag.ui import build_settings_pages
    build_settings_pages.register(app, ctx)
