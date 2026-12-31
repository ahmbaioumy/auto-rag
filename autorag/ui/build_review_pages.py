"""Admin routes for reviewing the questions of a Build and related safeguards.

The service is `app.state.build_review`. Its records are the persisted journal, never facts sent with a request.
A GET changes nothing."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui import build_review_view
from autorag.ui.admin_pages import AdminContext, done, guard, refused
from autorag.ui.server import _text

PATH = build_review_view.PATH
_FIELDS = ("factor", "day", "words")
_NUMBERED = ("code:", "name:", "cell:", "pick:", "mark:", "skip:")


def register(app: FastAPI, ctx: AdminContext) -> None:
    def say(key: str, **values: Any) -> str:
        return _text(ctx.config, key, **values)

    def shown(request: Request, token: str, body: str) -> Response:
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    async def read(request: Request):
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _ = checked
        service = getattr(app.state, "build_review", None)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        return admin, token, service

    @app.get(PATH)
    async def review(request: Request) -> Response:
        checked = await read(request)
        if isinstance(checked, Response):
            return checked
        _admin, token, service = checked
        wanted = request.query_params.get("at", "")
        data = await run_in_threadpool(service.page, int(wanted) if wanted.isdecimal() else None)
        return shown(request, token, build_review_view.page(data, say, request.cookies.get("csrf", "")))

    @app.get(PATH + "/private")
    async def private_page(request: Request) -> Response:
        checked = await read(request)
        if isinstance(checked, Response):
            return checked
        admin, token, service = checked
        columns = await run_in_threadpool(service.private_columns, admin)
        return shown(request, token, build_review_view.private(columns, say, request.cookies.get("csrf", "")))

    async def act(request: Request, name: str, operation: Any) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, form = checked
        service = getattr(app.state, "build_review", None)
        if service is None:
            return refused(ctx, request, token, "BUILD-REVIEW-NOT-READY", 503)
        result = await run_in_threadpool(operation, service, admin, form)
        found = None
        if isinstance(result, tuple):
            result, found = result
        if result == "confirm":
            return shown(request, token, build_review_view.confirm(found, form, say, request.cookies.get("csrf", "")))
        if result == "open":  # values are still undecided: the same page again, with the choices made
            data = await run_in_threadpool(service.page, found["at"])
            if data.get("question"):
                data["question"].update(sent=form, open=found["open"])
            return shown(request, token, build_review_view.page(data, say, request.cookies.get("csrf", "")))
        if result == "stale":
            return refused(ctx, request, token, "BUILD-REVIEW-STALE", 409)
        if result == "elsewhere":
            return refused(ctx, request, token, "BUILD-REVIEW-ELSEWHERE", 409)
        if result == "failed":
            return refused(ctx, request, token, "BUILD-REVIEW-FAILED", 409)
        if result != "saved":
            return refused(ctx, request, token, "UI-ADMIN-INPUT", 400)
        ctx.auth.audit_admin_action(admin, name, form.get("question_id") or form.get("column_id") or "build")
        return done(ctx, token, PATH + ("/private" if name == "build_review_private" else ""))

    def answer(service: Any, admin: str, form: dict[str, str]):
        fields = {k: v for k, v in form.items() if k in _FIELDS or k.startswith(_NUMBERED)}
        if set(form) - set(fields) - {"csrf_token", "question_id", "proposal_hash", "choice", "confirmed",
                                     "confirmation_hash", "seen"}:
            return "invalid"
        if form.get("confirmed", "yes") != "yes":
            return "invalid"
        if not (form.get("question_id") and form.get("proposal_hash") and form.get("choice")):
            return "invalid"
        return service.answer(admin, form["question_id"], form["proposal_hash"], form["choice"], fields,
                              "confirmed" in form, form.get("confirmation_hash"), form.get("seen"))

    def kept(service: Any, admin: str, form: dict[str, str]) -> str:
        names = ("table_id", "column_id", "row", "old", "value")
        if set(form) != {"csrf_token", *names}:
            return "invalid"
        return service.change_kept(*(form[name] for name in names))

    def batch(service: Any, admin: str, form: dict[str, str]) -> str:
        kept = [k[len("include:"):] for k in form if k.startswith("include:")]
        if set(form) - {"csrf_token", "question_id", "proposal_hash"} - {"include:" + k for k in kept}:
            return "invalid"
        if not (form.get("question_id") and form.get("proposal_hash")):
            return "invalid"
        if any(form["include:" + k] != "yes" for k in kept):
            return "invalid"
        return service.confirm_list(admin, form["question_id"], form["proposal_hash"], kept)

    def private(service: Any, admin: str, form: dict[str, str]) -> str:
        if set(form) - {"csrf_token", "column_id", "action", "acknowledged"}:
            return "invalid"
        column_id, action = form.get("column_id", ""), form.get("action", "")
        if not column_id or action not in {"open", "close"} or action == "open" and form.get("acknowledged") != "yes":
            return "invalid"
        return service.set_private_open(admin, column_id, action == "open")

    def publish(service: Any, admin: str, form: dict[str, str]) -> str:
        if set(form) - {"csrf_token", "without"} or form.get("without", "yes") != "yes":
            return "invalid"
        return service.publish(admin, without="without" in form)

    def plain(operation: Any):
        def run(service: Any, admin: str, form: dict[str, str]) -> str:
            return operation(service, admin) if set(form) == {"csrf_token"} else "invalid"
        return run

    for route, action_name, operation in (
            ("answer", "build_review_answer", answer), ("batch", "build_review_batch", batch),
            ("private", "build_review_private", private), ("kept", "build_review_kept", kept),
            ("finish", "build_review_finish", plain(lambda service, admin: service.finish(admin))),
            ("publish", "build_review_publish", publish),
            ("retry", "build_review_retry", plain(lambda service, admin: service.build_again(admin, False))),
            ("use-anyway", "build_review_inconsistent", plain(lambda service, admin: service.build_again(admin, True)))):
        def endpoint_for(name: str, run: Any):
            async def endpoint(request: Request) -> Response:
                return await act(request, name, run)
            return endpoint
        app.add_api_route(PATH + "/" + route, endpoint_for(action_name, operation), methods=["POST"],
                          name="build_review_" + route)
