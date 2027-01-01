"""Admin-facing setup checks and publication summary; decisions remain with the engine and server."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.ui.admin_pages import AdminContext, guard
from autorag.ui.server import _escape, _local_time, _log_fault, _text


_NO_RIGHTS = {"status": "no_rights", "message_id": "UI-FLOW-OWN-NO-RIGHTS"}



def _reader(config: Any, said: str) -> str:
    """The check gives the reader as a sentence; where only a text id is known, its sentence is shown."""
    return _text(config, said) if said.startswith("UI-") else said

def connection_result(config: Any, result: dict[str, Any], form: dict[str, str] | None = None,
                      csrf: str = "") -> str:
    message = '<p role="status">{}</p>'.format(_escape(result.get("message") or _text(
        config, str(result.get("message_id") or "UI-FLOW-CALC-NOT-CHECKED"))))
    if result.get("status") == "no_rights":
        return message + '<p><a class="button-link" href="/admin/users#my-account">{}</a></p>'.format(
            _escape(_text(config, "UI-FLOW-OWN-RIGHTS-LINK")))
    if result.get("status") == "choose_reading":
        choices = "".join('<label class="check"><input type="radio" name="reading_question" value="{}" required><span>{}</span></label>'.format(
            _escape(choice), _escape(choice)) for choice in result.get("choices", ()))
        form = form or {}
        hidden = "".join('<input type="hidden" name="{}" value="{}">'.format(key, _escape(form.get(key, "")))
                         for key in ("question", "known_number", "unit"))
        return message + '<form method="post" action="/admin/setup/own-number">{}{}{}<button>{}</button></form>'.format(
            '<input type="hidden" name="csrf_token" value="{}">'.format(_escape(csrf)), hidden, choices,
            _escape(_text(config, "UI-FLOW-BUTTON-READING")))
    if result.get("questions"):
        rows = []
        for question in result["questions"]:
            if question.get("ok") is False:  # the question, the app's own words, and where the admin can act
                href, label = (("/admin/model", "UI-SETUP-MODEL") if question.get("message_id") == "UI-FLOW-AI-TEST-FAILED"
                               else ("/admin/data", "UI-FLOW-CHANGE-MEANING"))
                rows.append('<li><p>{}</p><p>{}</p><p><a href="{}">{}</a></p></li>'.format(
                    _escape(question.get("question", "")), _escape(question.get("answer", "")), href,
                    _escape(_text(config, label))))
                continue
            figures = "".join("<p>{}</p>".format(_escape(_text(config, "UI-FLOW-RESULT-MEASURE",
                value="{}: {} {}".format(item.get("name", ""), item.get("value", ""), item.get("unit", "")))))
                              for item in question.get("checked_figures", ()))
            rows.append("<li><p>{}</p><p>{}</p><p>{} {}</p>{}</li>".format(
                _escape(question.get("question", "")),
                _escape(_reader(config, question.get("reader", "UI-FLOW-READER-APP"))),
                _escape(question.get("reading_question", "")),
                _escape(_reader(config, question.get("reading_reader", "UI-FLOW-READER-APP"))), figures))
        message += '<ol class="check-lines">{}</ol>'.format("".join(rows))
    if result.get("expected") is not None:
        message += "<p>{}</p><p>{}</p><p>{}</p>".format(
            _escape(_text(config, "UI-FLOW-RESULT-YOUR", value=result["expected"], unit=result.get("unit", ""))),
            _escape(_text(config, "UI-FLOW-RESULT-APP", value=result.get("calculated", ""),
                          unit=result.get("calculated_unit", ""))),
            _escape(_text(config, "UI-FLOW-RESULT-DIFFERENCE", value=result.get("difference", ""))))
        message += "<h2>{}</h2>".format(_escape(_text(config, "UI-FLOW-RESULT-READING")))
        for line in result.get("reading", ()):
            message += "<ul>{}</ul>".format("".join("<li>{}</li>".format(_escape(_text(config, key, value=line.get(field, ""))))
                for key, field in (("UI-FLOW-RESULT-MEASURE", "measure"), ("UI-FLOW-RESULT-FILTERS", "filters"),
                                   ("UI-FLOW-RESULT-PERIOD", "period"), ("UI-FLOW-RESULT-VERSION", "data_version"))))
        message += "<p>{}</p>".format(_escape(_reader(config, result.get("reader", "UI-FLOW-READER-APP"))))
        if result.get("status") == "different":
            message += '<p><a href="/admin/data">{}</a></p>'.format(_escape(_text(config, "UI-FLOW-CHANGE-MEANING")))
    return message


def publish_status(config: Any, readiness: dict[str, bool], steps: list[dict[str, Any]], csrf: str = "",
                   *, published: bool = False, published_at: str = "", users_with_rights: int = 0) -> str:
    if published:
        detail = _escape(_text(config, "UI-PUBLISH-OPENED-DETAIL", at=published_at, users=users_with_rights))
        users_link = _escape(_text(config, "UI-ADMIN-USERS"))
        return '<p role="status">{}</p><p><a class="button-link" href="/admin/users">{}</a></p>'.format(detail, users_link)
    step_states = {step.get("step"): step.get("state", "open") for step in steps}
    requirements = (("ai_tested", "ai", "UI-PUBLISH-NEEDS-AI_TESTED", "/admin/model"),
                    ("data_built_read", "build", "UI-PUBLISH-NEEDS-DATA_BUILT_READ", "/admin/data"),
                    ("step_4a", "check", "UI-PUBLISH-NEEDS-STEP_4A", "/admin/setup/check"),
                    ("update_succeeded", "updates", "UI-PUBLISH-NEEDS-UPDATE_SUCCEEDED", "/admin/update"),
                    ("user_with_rights", "publish", "UI-PUBLISH-NEEDS-USER_WITH_RIGHTS", "/admin/users"))
    missing = [(step, text, href) for key, step, text, href in requirements if readiness.get(key) is not True]
    items = "".join('<li data-step-state="{}"><a href="{}">{}</a></li>'.format(
        _escape(step_states.get(step, "open")), href, _escape(_text(config, text))) for step, text, href in missing)
    button = '<form method="post" action="/admin/publish"><input type="hidden" name="csrf_token" value="{}"><button{}>{}</button></form>'.format(
        _escape(csrf), " disabled" if missing else "", _escape(_text(config, "w2.screen.step_publish")))
    # while the button is closed, the one red button leads to the first thing that is still missing
    lead = '<p><a class="button-link" href="{}">{}</a></p>'.format(
        missing[0][2], _escape(_text(config, "UI-PUBLISH-GO-MISSING"))) if missing else ""
    return "<ul>{}</ul>{}{}".format(items, lead, button)


def try_form(config: Any, csrf: str) -> str:
    """One question to try, with a number the admin knows. It is an extra: the page's red button stays Publish."""
    return ('<h2>{}</h2><p>{}</p><form method="post" action="/admin/setup/own-number">'
            '<input type="hidden" name="csrf_token" value="{}">'
            '<label for="setup-question">{}</label><input id="setup-question" name="question" required>'
            '<label for="known-number">{}</label><input id="known-number" name="known_number" inputmode="decimal" required>'
            '<label for="known-unit">{}</label><input id="known-unit" name="unit">'
            '<button class="secondary">{}</button></form>').format(
        *(_escape(_text(config, key)) for key in ("UI-FLOW-OWN-HEADING", "UI-FLOW-OWN-HELP")), _escape(csrf),
        *(_escape(_text(config, key)) for key in ("UI-FLOW-FIELD-QUESTION", "UI-FLOW-FIELD-KNOWN-NUMBER",
                                                  "UI-FLOW-FIELD-UNIT", "UI-FLOW-BUTTON-COMPARE")))


def register(app: FastAPI, ctx: AdminContext) -> None:
    def _no_rights(admin: str) -> bool:
        """Both checks of step 4 say the same thing to an account that may see no table yet."""
        resources = ctx.knowledge.resources() if ctx.knowledge is not None else []
        return bool(resources) and not ctx.knowledge.may_see_any(admin, [path for path, _label in resources])

    def _readiness() -> dict[str, Any]:
        provider = getattr(app.state, "publish_readiness", None)
        try:
            found = provider() if callable(provider) else {}
        except Exception:
            found = {}
        return found if isinstance(found, dict) else {}

    def _publish_part(request: Request, quiet: bool = False) -> str:
        """The publish state and its button; `quiet` where another button of the page is the red one."""
        steps = ctx.step_state_provider() if callable(ctx.step_state_provider) else []
        state = ctx.publish_state.snapshot() if ctx.publish_state is not None else {}
        users_with_rights = 0
        if ctx.knowledge is not None:
            resources = ctx.knowledge.resources()
            users_with_rights = sum(1 for principal, active, _roles in ctx.auth.policy_snapshot()[1]
                                    if active and ctx.knowledge.may_see_any(principal, [path for path, _label in resources]))
        part = publish_status(ctx.config, _readiness(), steps, request.cookies.get("csrf", ""),
                              published=state.get("published") is True,
                              published_at=_local_time(ctx.config, state.get("published_at", "")),
                              users_with_rights=users_with_rights)
        return part.replace("<button>", '<button class="secondary">').replace(
            'class="button-link"', 'class="button-link secondary"') if quiet else part

    async def _checked_by_itself(admin: str) -> str:
        """The connection check runs when the page opens, once everything it needs is there and it has not passed."""
        checks, ready = getattr(app.state, "flow_checks", None), _readiness()
        if checks is None or ready.get("step_4a") is True or not (ready.get("ai_tested") and ready.get("data_built_read")):
            return ""
        result = (dict(_NO_RIGHTS) if _no_rights(admin) else await run_in_threadpool(checks.benchmark, admin))
        return '<h2>{}</h2>{}'.format(_escape(_text(ctx.config, "UI-FLOW-CHECK-HEADING")),
                                      connection_result(ctx.config, result))

    @app.get("/admin/setup/check")
    async def setup_check_page(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        _admin, token, _data = checked
        csrf = '<input type="hidden" name="csrf_token" value="{}">'.format(_escape(request.cookies.get("csrf", "")))
        body = '<h2>{}</h2><p>{}</p><form method="post" action="/admin/setup/check">{}<button>{}</button></form>' \
               '<h2>{}</h2><p>{}</p><form method="post" action="/admin/setup/own-number">{}{}{}{}<button class="secondary">{}</button></form>'.format(
            _escape(_text(ctx.config, "UI-FLOW-CHECK-HEADING")), _escape(_text(ctx.config, "UI-FLOW-CHECK-HELP")),
            csrf, _escape(_text(ctx.config, "UI-FLOW-BUTTON-THREE")),
            _escape(_text(ctx.config, "UI-FLOW-OWN-HEADING")), _escape(_text(ctx.config, "UI-FLOW-OWN-HELP")), csrf,
            '<label for="setup-question">{}</label><input id="setup-question" name="question" required>'.format(
                _escape(_text(ctx.config, "UI-FLOW-FIELD-QUESTION"))),
            '<label for="known-number">{}</label><input id="known-number" name="known_number" inputmode="decimal" required>'.format(
                _escape(_text(ctx.config, "UI-FLOW-FIELD-KNOWN-NUMBER"))),
            '<label for="known-unit">{}</label><input id="known-unit" name="unit">'.format(
                _escape(_text(ctx.config, "UI-FLOW-FIELD-UNIT"))),
            _escape(_text(ctx.config, "UI-FLOW-BUTTON-COMPARE")))
        result = ctx.page(body, 200)
        ctx.keep_session(result, token)
        return result

    @app.post("/admin/setup/check")
    async def setup_check_run(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        checks = getattr(app.state, "flow_checks", None)
        result = (dict(_NO_RIGHTS) if _no_rights(admin) else
                  await run_in_threadpool(checks.benchmark, admin) if checks is not None else
                  {"ok": False, "message_id": "UI-SETUP-NOT-READY"})
        body = '<h2>{}</h2>{}'.format(_escape(_text(ctx.config, "UI-FLOW-CHECK-HEADING")),
                                     connection_result(ctx.config, result))
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    @app.post("/admin/setup/own-number")
    async def setup_own_number(request: Request) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        checks = getattr(app.state, "flow_checks", None)
        try:
            result = (dict(_NO_RIGHTS) if _no_rights(admin) else
                      await run_in_threadpool(checks.own_number, admin, data.get("question", ""),
                          data.get("known_number", ""), data.get("unit", ""), data.get("reading_question", ""))
                      if checks is not None else {"status": "not_checked", "message_id": "UI-SETUP-NOT-READY"})
        except Exception as error:
            _log_fault(error)
            logging.getLogger(__name__).error("setup_own_number_failed error_type=%s", type(error).__name__)
            result = {"status": "not_checked", "message": _text(ctx.config, "UI-FLOW-OWN-NUMBER-ERROR",
                                                                  reason=type(error).__name__)}
        body = '<h2>{}</h2>{}{}'.format(_escape(_text(ctx.config, "UI-FLOW-OWN-HEADING")),
            connection_result(ctx.config, result, data, request.cookies.get("csrf", "")),
            _publish_part(request, quiet=result.get("status") in ("choose_reading", "no_rights")))
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response

    @app.get("/admin/setup/publish")
    async def setup_publish_page(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        admin, token, _data = checked
        published = ctx.publish_state is not None and ctx.publish_state.snapshot().get("published") is True
        tried = "" if published else await _checked_by_itself(admin) + try_form(
            ctx.config, request.cookies.get("csrf", ""))
        body = '<h1>{}</h1>{}{}'.format(_escape(_text(ctx.config, "w2.screen.step_publish")), _publish_part(request), tried)
        response = ctx.page(body, 200)
        ctx.keep_session(response, token)
        return response
