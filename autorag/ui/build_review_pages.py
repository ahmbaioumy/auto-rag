"""Admin routes for reviewing saved Build questions and related safeguards.

The Build service is supplied as ``app.state.build_review``. Its records are
the persisted journal questions, not request supplied page facts.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui import build_review_view
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _text

PATH = "/admin/build-review"


def _service(app: FastAPI) -> Any:
    return getattr(app.state, "build_review", None)


def register(app: FastAPI, ctx: AdminContext) -> None:
    def say(key: str, **values: Any) -> str:
        return _text(ctx.config, key, **values)

    @app.get(PATH)
    async def review(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _ = checked
        service = _service(app)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        data = await run_in_threadpool(service.review_page, admin)
        wanted = request.query_params.get("question", "")
        index = next((n for n, item in enumerate(data.get("questions", ())) if item.get("id") == wanted), 0)
        response = ctx.page(build_review_view.page(data, say, request.cookies.get("csrf", ""), index=index), 200)
        ctx.keep_session(response, token)
        return response

    async def act(request: Request, name: str, operation: Any) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, form = checked
        service = _service(app)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        result = await run_in_threadpool(operation, service, admin, form)
        if result == "stale":
            return refused(ctx, request, token, "BUILD-REVIEW-STALE", 409)
        if result != "saved":
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        ctx.auth.audit_admin_action(admin, name, form.get("question_id") or form.get("column_id") or "build")
        return done(ctx, token, PATH)

    def answer(service: Any, admin: str, form: dict[str, str]) -> str:
        if set(form) - {"csrf_token", "question_id", "proposal_hash", "choice", "verbatim", "plausibility_confirmed"}:
            return "invalid"
        if "plausibility_confirmed" in form and form["plausibility_confirmed"] != "yes":
            return "invalid"
        question_id = form.get("question_id", "")
        choice_id = form.get("choice", "")
        if not question_id or not form.get("proposal_hash") or not choice_id:
            return "invalid"
        return service.answer(admin, question_id, form["proposal_hash"], choice_id, form.get("verbatim", ""),
                              form.get("plausibility_confirmed") == "yes")

    def batch(service: Any, admin: str, form: dict[str, str]) -> str:
        if any(key not in {"csrf_token", "question_id"} and not key.startswith("include:") for key in form):
            return "invalid"
        question_id = form.get("question_id", "")
        selected = tuple(key[len("include:"):] for key, value in form.items()
                         if key.startswith("include:") and value == "yes")
        if not question_id or any(not key[len("include:"):] or value != "yes" for key, value in form.items()
                               if key.startswith("include:")):
            return "invalid"
        return service.confirm_clear_matches(admin, question_id, selected)

    def private(service: Any, admin: str, form: dict[str, str]) -> str:
        if set(form) - {"csrf_token", "column_id", "action", "acknowledged"}:
            return "invalid"
        column_id, action = form.get("column_id", ""), form.get("action", "")
        if not column_id or action not in {"open", "close"} or action == "open" and form.get("acknowledged") != "yes":
            return "invalid"
        return service.set_private_open(admin, column_id, action == "open")

    def retry(service: Any, admin: str, _form: dict[str, str]) -> str:
        if set(_form) != {"csrf_token"}:
            return "invalid"
        return service.retry_copy(admin)

    def inconsistent(service: Any, admin: str, _form: dict[str, str]) -> str:
        if set(_form) != {"csrf_token"}:
            return "invalid"
        return service.accept_inconsistent_copy(admin)

    for route, action_name, operation in (("answer", "build_review_answer", answer),
                                           ("batch", "build_review_batch", batch),
                                           ("private", "build_review_private", private),
                                           ("retry", "build_review_retry", retry),
                                           ("use-anyway", "build_review_inconsistent", inconsistent)):
        async def endpoint(request: Request, _name: str = action_name, _operation: Any = operation) -> Response:
            return await act(request, _name, _operation)
        app.add_api_route(PATH + "/" + route, endpoint, methods=["POST"], name="build_review_" + route)
