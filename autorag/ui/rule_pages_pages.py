"""Authenticated report-rule page routes. Reading, questions and publishing are engine/report_rules."""
from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui import rule_pages_view
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _post_is_same_origin, _text

PATH = rule_pages_view.PATH


class Words:
    """The page words of the report rules; `text(key)`: a catalogue text, "" when there is none."""

    def __init__(self, config: Any) -> None:
        self.config = config

    def __call__(self, key: str, **values: Any) -> str:
        return _text(self.config, "RULE-PAGES-" + key.replace("_", "-").upper(), **values)

    def text(self, key: str) -> str:
        found = _text(self.config, key)
        return "" if found == key else found


def enabled(config: Any) -> bool:
    return config.engine_setting("report_rules", "enabled") is True


def register(app: FastAPI, ctx: AdminContext) -> None:
    say = Words(ctx.config)

    async def checked(request: Request):
        found = await guard(ctx, request, post=False)
        if isinstance(found, Response):
            return found
        admin, token, _form = found
        if not enabled(ctx.config) or getattr(app.state, "rule_pages", None) is None:
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 404)
        return admin, token, app.state.rule_pages

    def shown(request: Request, token: str, data: Any) -> Response:
        wanted = request.query_params.get("page", "0")
        body = rule_pages_view.page(data, say, request.cookies.get("csrf", ""), int(wanted) if wanted.isdecimal() else 0,
                                    int(ctx.config.engine_setting("report_rules", "page_size")))
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    @app.get(PATH)
    async def overview(request: Request) -> Response:
        found = await checked(request)
        if isinstance(found, Response):
            return found
        admin, token, service = found
        question = request.query_params.get("question", "")
        try:
            data = await run_in_threadpool(service.question, question, admin) if question \
                else await run_in_threadpool(service.overview, admin)
        except Exception:  # noqa: BLE001 - the page says so; the layer in use is untouched
            data = {"screen": "error"}
        return shown(request, token, data)

    @app.get(PATH + "/add")
    async def add_page(request: Request) -> Response:
        found = await checked(request)
        if isinstance(found, Response):
            return found
        return shown(request, found[1], {"screen": "add"})

    async def form_of(request: Request):
        """A large form: the same limit and origin check as the Excel upload."""
        found = await checked(request)
        if isinstance(found, Response):
            return found
        admin, token, service = found
        limit = int(ctx.config.engine_setting("sources_admin", "excel_upload_body_bytes"))
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > limit:
                return refused(ctx, request, token, "UI-REQUEST-TOO-LARGE", 413)
        from autorag.ui.sources_pages import _form

        values = _form(bytes(body))
        if not _post_is_same_origin(request, values, ctx.sessions):
            return refused(ctx, request, token, "UI-REQUEST-REFUSED", 403)
        return admin, token, service, values

    async def act(request: Request, name: str, operation: Any) -> Response:
        found = await form_of(request)
        if isinstance(found, Response):
            return found
        admin, token, service, values = found
        result = await run_in_threadpool(operation, service, admin, values)
        if result != "saved":
            return refused(ctx, request, token, {"stale": "BUILD-REVIEW-STALE", "failed": "BUILD-REVIEW-FAILED"}
                           .get(result, "UI-ADMIN-INPUT"), 400 if result == "invalid" else 409)
        ctx.auth.audit_admin_action(admin, name, values.get("question_id") or "report_rules")
        return done(ctx, token, PATH)

    def add(service: Any, admin: str, values: dict[str, str]) -> str:
        try:
            files = {key[5:]: base64.b64decode(value, validate=True)
                     for key, value in values.items() if key.startswith("file:")}
        except (binascii.Error, ValueError):
            return "invalid"
        return "saved" if service.add(files) else "invalid"

    @app.post(PATH + "/add")
    async def add_files(request: Request) -> Response:
        return await act(request, "report_rules_add", add)

    @app.post(PATH + "/answer")
    async def answer(request: Request) -> Response:
        return await act(request, "report_rules_answer", lambda service, admin, values: service.decide(
            admin, values.get("question_id", ""), values.get("choice", "")))

    @app.post(PATH + "/publish")
    async def publish(request: Request) -> Response:
        return await act(request, "report_rules_publish", lambda service, admin, values: service.publish(admin))
