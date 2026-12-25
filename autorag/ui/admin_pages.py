"""Admin pages (WO-APP8 A3, A4): users and rights; "Confirm data" (the open source review, confirmed with one button). Only administrators, only from this computer (loopback address).

Every route, GET and POST, runs the same guard in this order: this computer -> signed in (else the sign-in page) -> for a POST
the body size, same origin and CSRF token -> administrator role. Every change writes one audit row (`AuthStore.audit_admin_action`:
the signed-in admin, the action and the user or role it changed; never a password). All texts are catalogue ids (proposal file);
plain HTML with labels, no template or CSS of its own. Existing parts only: AuthStore (users, roles, rights, last-admin guard),
csv_import (CSV user preview), the active knowledge layer (`app_main.AdminKnowledge`) for the rights boxes.
"""
from __future__ import annotations

import asyncio
import csv
import hmac
import io
import secrets
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from autorag.engine.auth_session import AuthError
from autorag.ui.csv_import import preview_users_csv
from autorag.ui.server import _error_response, _escape, _post_is_same_origin, _request_form, _text, _ui_setting

_BOX = "r:"  # a rights check box: name "r:<ACL path>" (unique names: the form reader refuses repeated keys)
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
    recovery_codes: Any = None
    pending_recovery_codes: list[dict[str, str]] | None = None  # "code" empty = replaced by a newer one
    session_binding: Callable[[str], str] | None = None


def _t(ctx: AdminContext, key: str, **values: Any) -> str:
    return _escape(_text(ctx.config, key, **values))


def _hidden(name: str, value: str) -> str:
    return '<input type="hidden" name="{}" value="{}">'.format(_escape(name), _escape(value))


def form(ctx: AdminContext, request: Request, action: str, inner: str, button: str) -> str:
    """One POST form with the CSRF token of this session."""
    return '<form method="post" action="{}">{}{}<button type="submit">{}</button></form>'.format(
        _escape(action), _hidden("csrf_token", request.cookies.get("csrf", "")), inner, _t(ctx, button))


def field(ctx: AdminContext, name: str, label: str, kind: str = "text", autocomplete: str = "off") -> str:
    ident = "admin-" + name
    return '<label for="{}">{}</label><input id="{}" name="{}" type="{}" autocomplete="{}" required>'.format(
        ident, _t(ctx, label), ident, _escape(name), kind, autocomplete)


async def guard(ctx: AdminContext, request: Request, post: bool) -> tuple[str, str, dict[str, str]] | Response:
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
        found = await _request_form(request, ctx.config, _LIMIT_KEY)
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
    rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(
        _escape(user), _escape(", ".join(user_roles)), _t(ctx, "UI-ADMIN-ACTIVE" if active else "UI-ADMIN-BLOCKED"))
        for user, active, user_roles in users)
    table = "<table><thead><tr><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>".format(
        _t(ctx, "UI-USERNAME"), _t(ctx, "UI-ROLE"), _t(ctx, "UI-ADMIN-STATE"), rows)
    options = "".join('<option value="{0}">{0}</option>'.format(_escape(role)) for role in roles)
    role_select = '<label for="admin-role">{}</label><select id="admin-role" name="role" required>{}</select>'.format(
        _t(ctx, "UI-ROLE"), options)
    create = form(ctx, request, "/admin/users/create", field(ctx, "username", "UI-USERNAME") + role_select +
                  field(ctx, "temporary_password", "UI-ADMIN-TEMP-PASSWORD", "password", "new-password"), "UI-ADMIN-CREATE-USER")
    reset = form(ctx, request, "/admin/users/reset", field(ctx, "username", "UI-USERNAME") +
                 field(ctx, "temporary_password", "UI-ADMIN-TEMP-PASSWORD", "password", "new-password"), "UI-ADMIN-RESET")
    block = form(ctx, request, "/admin/users/block", field(ctx, "username", "UI-USERNAME"), "UI-ADMIN-BLOCK")
    csv_form = form(ctx, request, "/admin/users/import", '<label for="admin-csv">{}</label><textarea id="admin-csv" name="csv" '
                    'required></textarea>'.format(_t(ctx, "UI-CSV-HEADER")), "UI-ADMIN-IMPORT")
    new_role = form(ctx, request, "/admin/roles/create", field(ctx, "role", "UI-ROLE"), "UI-ADMIN-CREATE-ROLE")
    resources = ctx.knowledge.resources() if ctx.knowledge is not None else []
    allowed = {(role, res) for role, res, effect in rules if effect == "allow"}
    rights = []
    for index, role in enumerate(roles):
        boxes = "".join('<p><input id="box-{0}-{1}" type="checkbox" name="{2}"{3}><label for="box-{0}-{1}">{4}</label></p>'.format(
            index, number, _escape(_BOX + path), " checked" if (role, path) in allowed else "", _escape(label))
            for number, (path, label) in enumerate(resources))
        rights.append("<fieldset><legend>{}</legend>{}</fieldset>".format(
            _escape(role), form(ctx, request, "/admin/rights", _hidden("role", role) + boxes, "UI-SAVE")))
    no_data = "" if resources else "<p>{}</p>".format(_t(ctx, "UI-ADMIN-NO-DATA"))
    return ("<h1>{}</h1>{}<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}<h2>{}</h2>{}{}").format(
        _t(ctx, "UI-ADMIN-USERS"), table, _t(ctx, "UI-ADMIN-CREATE-USER"), create, _t(ctx, "UI-ADMIN-RESET"), reset,
        _t(ctx, "UI-ADMIN-BLOCK"), block, _t(ctx, "UI-ADMIN-IMPORT"), csv_form, _t(ctx, "UI-ADMIN-CREATE-ROLE"), new_role,
        _t(ctx, "UI-ADMIN-RIGHTS"), no_data, "".join(rights))


def _data_body(ctx: AdminContext, request: Request, principal: str) -> str:
    """The open source review in simple words: each column with what it is now and what is proposed, each proposed binding, and
    one button. Names and tags only, never a value (hidden entries are left out by AdminKnowledge.review)."""
    if ctx.knowledge is None:
        return "<h1>{}</h1><p>{}</p>".format(_t(ctx, "UI-ADMIN-DATA"), _t(ctx, "UI-ADMIN-NO-DATA"))
    review = ctx.knowledge.review(principal)
    undecided = "".join("<li>{}</li>".format(_escape(path) if path else _t(ctx, "UI-ADMIN-PROTECTED-COLUMN", number=number))
                        for number, path in enumerate(review["undecided"], 1))
    if undecided:  # not part of the button: these stay hidden from users and from the AI
        undecided = "<h2>{}</h2><p>{}</p><ul>{}</ul>".format(_t(ctx, "UI-ADMIN-DECIDE"), _t(ctx, "UI-ADMIN-DECIDE-WHY"), undecided)
    if not review["open"]:
        return "<h1>{}</h1><p>{}</p>{}".format(_t(ctx, "UI-ADMIN-DATA"), _t(ctx, "UI-ADMIN-DATA-NOTHING"), undecided)
    rows = "".join("<tr><td>{}</td><td>{}</td><td>{}</td></tr>".format(_escape(path), _t(ctx, "UI-TAG-" + now), _t(ctx, "UI-TAG-" + proposed))
                   for path, now, proposed in review["columns"])
    columns = "<table><thead><tr><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>".format(
        _t(ctx, "UI-ADMIN-COLUMN"), _t(ctx, "UI-ADMIN-NOW"), _t(ctx, "UI-ADMIN-PROPOSED"), rows)
    bindings = "".join("<li>{}</li>".format(_t(ctx, "UI-ADMIN-BINDING", field=field, place=place)) for field, place in review["bindings"])
    button = form(ctx, request, "/admin/data/confirm", _hidden("fingerprint", review["fingerprint"]), "UI-ADMIN-CONFIRM")
    return "<h1>{}</h1><p>{}</p><h2>{}</h2>{}<h2>{}</h2><ul>{}</ul>{}{}".format(
        _t(ctx, "UI-ADMIN-DATA"), _t(ctx, "UI-ADMIN-DATA-WHY"), _t(ctx, "UI-ADMIN-COLUMNS"), columns, _t(ctx, "UI-ADMIN-BINDINGS"),
        bindings, button, undecided)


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
    pending_recovery_codes = ctx.pending_recovery_codes if ctx.pending_recovery_codes is not None else []
    rotation_lock = asyncio.Lock()  # one rotation or confirmation at a time: the list and the code file stay in step

    @app.get("/admin")
    async def admin_home(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _ = checked
        body = '<h1>{}</h1><ul><li><a href="/admin/users">{}</a></li><li><a href="/admin/data">{}</a></li></ul>'.format(
            _t(ctx, "UI-ADMIN"), _t(ctx, "UI-ADMIN-USERS"), _t(ctx, "UI-ADMIN-DATA"))
        if ctx.recovery_codes is not None and not ctx.recovery_codes.file_path.exists():
            body += '<p>{}</p><p><a href="/admin/recovery-code">{}</a></p>'.format(
                _t(ctx, "UI-ADMIN-RECOVERY-MISSING"), _t(ctx, "UI-ADMIN-RECOVERY-NEW"))
        else:
            if ctx.recovery_codes is not None and ctx.recovery_codes.needs_confirmation():
                body += '<p>{}</p>'.format(_t(ctx, "UI-ADMIN-RECOVERY-UNCONFIRMED"))
            body += '<p><a href="/admin/recovery-code">{}</a></p>'.format(_t(ctx, "UI-ADMIN-RECOVERY-NEW"))
        result = ctx.page(body, HTTPStatus.OK)
        ctx.keep_session(result, token)
        return result

    @app.get("/admin/recovery-code")
    async def admin_recovery_code_page(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _ = checked
        body = '<h1>{}</h1>'.format(_t(ctx, "UI-ADMIN-RECOVERY-NEW"))
        body += form(ctx, request, "/admin/recovery-code/rotate",
                     field(ctx, "password", "UI-CURRENT-PASSWORD", "password", "current-password"),
                     "UI-ADMIN-RECOVERY-NEW")
        result = ctx.page(body, HTTPStatus.OK)
        ctx.keep_session(result, token)
        return result

    def confirm_fields(request: Request, entry: dict[str, str]) -> str:
        return form(ctx, request, "/admin/recovery-code/confirm",
                    _hidden("rotation", entry["id"]) + field(ctx, "confirmation", "UI-RECOVERY-CONFIRM-FIELD"),
                    "UI-RECOVERY-CONFIRM")

    @app.post("/admin/recovery-code/rotate")
    async def admin_recovery_code_rotate(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        if ctx.recovery_codes is None:
            return refused(ctx, request, token, "UI-ADMIN-INPUT", HTTPStatus.BAD_REQUEST)
        binding = ctx.session_binding(token) if ctx.session_binding is not None else ""
        async with rotation_lock:
            try:  # a wrong password changes nothing: an earlier page stays usable
                code = await run_in_threadpool(ctx.recovery_codes.replace_with_password, ctx.auth, principal,
                                               data.get("password", ""))
            except AuthError:
                return refused(ctx, request, token, "UI-ADMIN-INPUT", HTTPStatus.BAD_REQUEST)
            for item in pending_recovery_codes:
                item["code"] = ""  # every earlier code is dead now
            pending_recovery_codes[:] = [item for item in pending_recovery_codes
                                         if not (item["principal"] == principal and item["binding"] == binding)]
            entry = {"principal": principal, "binding": binding, "code": code,
                     "id": secrets.token_urlsafe(int(ctx.config.engine_setting("g9_security", "bootstrap_token_bytes")))}
            pending_recovery_codes.append(entry)
        ctx.auth.audit_admin_action(principal, "recovery_code_rotate", principal)
        body = "<h1>{}</h1><p>{}</p><pre>{}</pre>".format(
            _t(ctx, "UI-ADMIN-RECOVERY-NEW"),
            _t(ctx, "UI-RECOVERY-CODE-ONCE", count=len(ctx.recovery_codes.confirmation_suffix(code))), _escape(code))
        result = ctx.page(body + confirm_fields(request, entry), HTTPStatus.OK)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/recovery-code/confirm")
    async def admin_recovery_code_confirm(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        principal, token, data = checked
        binding = ctx.session_binding(token) if ctx.session_binding is not None else ""
        async with rotation_lock:
            entry = next((item for item in pending_recovery_codes
                          if hmac.compare_digest(item.get("principal", ""), principal)
                          and hmac.compare_digest(item.get("binding", ""), binding)), None)
            if ctx.recovery_codes is None or entry is None:
                return refused(ctx, request, token, "UI-ADMIN-INPUT", HTTPStatus.BAD_REQUEST)
            code = entry["code"]
            if not code or data.get("rotation", entry["id"]) != entry["id"]:
                return refused(ctx, request, token, "UI-RECOVERY-CODE-REPLACED", HTTPStatus.CONFLICT)
            suffix = ctx.recovery_codes.confirmation_suffix(code)
            if not hmac.compare_digest(data.get("confirmation", "").strip().encode(), suffix.encode()):
                body = '<h1>{}</h1><p class="notice" role="alert">{}</p>'.format(
                    _t(ctx, "UI-ADMIN-RECOVERY-NEW"), _t(ctx, "UI-ADMIN-RECOVERY-CONFIRM-WRONG", count=len(suffix)))
                result = ctx.page(body + confirm_fields(request, entry), HTTPStatus.BAD_REQUEST)
                ctx.keep_session(result, token)
                return result
            try:
                await run_in_threadpool(ctx.recovery_codes.mark_confirmed, code)
            except AuthError:  # replaced meanwhile from another place (first-run page or recovery start)
                return refused(ctx, request, token, "UI-RECOVERY-CODE-REPLACED", HTTPStatus.CONFLICT)
            pending_recovery_codes.remove(entry)
        return done(ctx, token, "/admin")

    @app.get("/admin/users")
    async def admin_users(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _ = checked
        result = ctx.page(await run_in_threadpool(_users_body, ctx, request), 200)
        ctx.keep_session(result, token)
        return result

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
        offered = {path for path, _label in (ctx.knowledge.resources() if ctx.knowledge is not None else [])}
        wanted = {key[len(_BOX):] for key in data if key.startswith(_BOX)} & offered  # a box outside the knowledge layer: ignored
        current = {res for r, res, effect in ctx.auth.policy_snapshot()[2] if r == role and effect == "allow"} & offered
        try:
            if wanted - current:
                await run_in_threadpool(ctx.auth.grant_resource, role, sorted(wanted - current))
            if current - wanted:
                await run_in_threadpool(ctx.auth.revoke_resource, role, sorted(current - wanted))
        except AuthError:
            return refused(ctx, request, token, "UI-ADMIN-CHANGE-REFUSED", 409)
        ctx.auth.audit_admin_action(admin, "rights_change", role)
        return done(ctx, token, "/admin/users")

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
        result = ctx.page(await run_in_threadpool(_data_body, ctx, request, principal), 200)
        ctx.keep_session(result, token)
        return result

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
        return done(ctx, token, "/admin/data")
