"""Authenticated report-rule page routes. Parsing and file handling belong to the source service."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response

from autorag.ui import rule_pages_view
from autorag.ui.admin_pages import AdminContext, guard
from autorag.ui.server import _text, _ui_setting


def register(app: FastAPI, ctx: AdminContext) -> None:
    def say(key: str, **values: Any) -> str:
        name = "RULE-PAGES-" + key.replace("_", "-").upper()
        return _text(ctx.config, name, **values)

    def setting(key: str) -> Any:
        found = _ui_setting(ctx.config, "rule_pages", key)
        return found.get("default") if isinstance(found, dict) else found

    async def render(request: Request, screen: str) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _form = checked
        service = getattr(app.state, "rule_pages", None)
        try:
            if screen == "add":
                data = {"screen": "add"}
            elif service is None:
                data = {"screen": "empty"}
            else:
                question = request.query_params.get("question", "")
                comparison = request.query_params.get("comparison", "")
                if question:
                    data = service.question(question)
                elif comparison:
                    data = service.comparison(comparison)
                else:
                    data = service.overview()
            page_size = int(setting("page_size"))
            step_limit = int(setting("step_limit"))
            page_number = int(request.query_params.get("page", "0")) if request.query_params.get("page", "0").isdecimal() else 0
            body = rule_pages_view.page(data, say, request.cookies.get("csrf", ""), page_number,
                                        page_size, step_limit)
        except Exception:
            body = rule_pages_view.page({"screen": "error"}, say, request.cookies.get("csrf", ""), 0,
                                        int(setting("page_size")), int(setting("step_limit")))
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    @app.get(rule_pages_view.PATH)
    async def overview(request: Request) -> Response:
        return await render(request, "overview")

    @app.get(rule_pages_view.PATH + "/add")
    async def add(request: Request) -> Response:
        return await render(request, "add")
