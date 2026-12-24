"""Loopback-only login and chat web adapter for the existing AutoRAG services."""
from __future__ import annotations

import collections
import contextlib
import hmac
import hashlib
import logging
import secrets
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import parse_qs, urlsplit

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
import uvicorn
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from autorag.engine.auth_session import AuthError
from autorag.engine.config import ConfigError
from autorag.ui.pages import render_first_admin, render_login, render_password_change, render_status
from autorag.ui.render import render_app_shell


# Not "no-referrer": with it Chromium sends "Origin: null" on form posts, which _post_is_same_origin refuses.
_REFERRER_POLICY = "same-origin"


class Answers(Protocol):
    def ask(self, principal_id: str, conversation_id: str, question: str) -> Any: ...


class StatusProvider(Protocol):
    def get_status(self, principal_id: str) -> Any: ...


@dataclass
class Turn:
    question: str
    answer: Any


@dataclass
class Conversation:
    owner: str
    turns: list[Turn] = field(default_factory=list)


class HistoryStore(Protocol):
    def create(self, principal_id: str) -> str: ...

    def owned(self, principal_id: str, ident: str) -> Conversation | None: ...

    def for_principal(self, principal_id: str) -> list[tuple[str, Conversation]]: ...

    def append(self, principal_id: str, ident: str, turn: Turn) -> bool: ...


class MemoryHistory:
    """Per-process answer history; only answers returned by ask are initially stored.

    B7: `max_turns` (the answer service's `max_records`, one common limit) bounds the turns of all users together; the oldest
    turn goes first and `on_drop(principal_id, release_id)` lets the answer service drop its release record too; the service
    calls `drop_release` when it drops a record first. Never one without the other. Callbacks run outside the lock."""

    def __init__(self, max_turns: int | None = None, on_drop: Callable[[str, str], None] | None = None) -> None:
        self.items: dict[str, Conversation] = {}
        self._lock = threading.RLock()
        self._max = max_turns
        self._on_drop = on_drop
        self._order: collections.deque[tuple[str, Turn]] = collections.deque()  # every stored turn, oldest first

    @staticmethod
    def _release_id(turn: Turn) -> str:
        answer = turn.answer
        return str((answer.get("release_id", "") if isinstance(answer, dict) else getattr(answer, "release_id", "")) or "")

    def _remove(self, ident: str, turn: Turn) -> None:
        item = self.items.get(ident)
        if item is None:
            return
        item.turns = [t for t in item.turns if t is not turn]
        if not item.turns:
            self.items.pop(ident, None)

    def drop_release(self, principal_id: str, release_id: str) -> None:
        """B7: the answer service dropped this release record: its turn goes too."""
        if not release_id:
            return
        with self._lock:
            for ident, turn in [(i, t) for i, t in self._order if self._release_id(t) == release_id]:
                item = self.items.get(ident)
                if item is not None and hmac.compare_digest(item.owner.encode("utf-8"), principal_id.encode("utf-8")):
                    self._remove(ident, turn)
                    self._order = collections.deque((i, t) for i, t in self._order if t is not turn)

    def create(self, principal_id: str) -> str:
        with self._lock:
            ident = secrets.token_urlsafe(24)
            self.items[ident] = Conversation(principal_id)
            return ident

    def owned(self, principal_id: str, ident: str) -> Conversation | None:
        with self._lock:
            item = self.items.get(ident)
            same_owner = item is not None and hmac.compare_digest(item.owner.encode("utf-8"), principal_id.encode("utf-8"))
            return Conversation(item.owner, list(item.turns)) if same_owner else None

    def for_principal(self, principal_id: str) -> list[tuple[str, Conversation]]:
        with self._lock:
            return [(ident, Conversation(item.owner, list(item.turns))) for ident, item in self.items.items()
                    if hmac.compare_digest(item.owner.encode("utf-8"), principal_id.encode("utf-8"))]

    def append(self, principal_id: str, ident: str, turn: Turn) -> bool:
        with self._lock:
            item = self.items.get(ident)
            if item is None or not hmac.compare_digest(item.owner.encode("utf-8"), principal_id.encode("utf-8")):
                return False
            item.turns.append(turn)
            self._order.append((ident, turn))
            dropped: list[tuple[str, str]] = []
            while self._max is not None and len(self._order) > max(int(self._max), 1):  # B7: the oldest turn goes first
                old_ident, old_turn = self._order.popleft()
                owner = self.items[old_ident].owner if old_ident in self.items else ""
                self._remove(old_ident, old_turn)
                dropped.append((owner, self._release_id(old_turn)))
        for owner, release_id in dropped:  # outside the lock: the answer service takes its own lock
            if self._on_drop is not None and owner and release_id:
                with contextlib.suppress(Exception):
                    self._on_drop(owner, release_id)
        return True


def _text(config: Any, key: str, **values: Any) -> str:
    """The catalogue text of `key` (settings catalogue first, then the proposal file). A missing or broken text never breaks a
    page: the id itself is shown and the missing id is logged (ids only, no values)."""
    try:
        return str(config.get_message(key, **values))
    except (KeyError, ConfigError):
        pass
    try:
        path = Path(__file__).with_name("strings.proposal.yaml")
        catalogue = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(catalogue, dict) and key in catalogue:
            return str(catalogue[key]).format(**values)
    except (OSError, yaml.YAMLError, KeyError, IndexError, ValueError):
        pass
    logging.getLogger(__name__).error("ui_text_missing key=%s", key)
    return key


def _catalog(config: Any, keys: tuple[str, ...]) -> dict[str, str]:
    return {key: _text(config, key) for key in keys}


def _form(request_body: bytes) -> dict[str, str]:
    try:
        parsed = parse_qs(request_body.decode("utf-8", errors="strict"), keep_blank_values=True)
    except (UnicodeDecodeError, ValueError):
        return {}
    if any(len(values) != 1 for values in parsed.values()):
        return {}
    return {key: values[0] for key, values in parsed.items() if values}


async def _request_form(request: Request, config: Any, limit_key: str = "max_request_body_bytes") -> dict[str, str] | None:
    limit = int(_ui_setting(config, "web", limit_key))
    content_length = request.headers.get("content-length", "")
    if content_length:
        try:
            if int(content_length) > limit:
                return None
        except ValueError:
            return {}
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/x-www-form-urlencoded":
        return {}
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            return None
        body.extend(chunk)
    return _form(bytes(body))


def _ui_setting(config: Any, section: str, key: str) -> Any:
    try:
        return config.engine_setting(section, key)
    except (KeyError, ConfigError):
        settings = yaml.safe_load(Path(__file__).with_name("settings.proposal.yaml").read_text(encoding="utf-8"))
        return settings[section][key]


def _session_binding(sessions: Any, token: str) -> str:
    claims = sessions.peek(token)
    return "{}|{}|{}|{}".format(claims.principal_id, claims.session_generation, claims.issued_at, getattr(claims, "token_id", ""))


def _csrf_value(sessions: Any, binding: str) -> str:
    return hmac.new(sessions.derive("web-csrf"), binding.encode("utf-8"), hashlib.sha256).hexdigest()


def _post_is_same_origin(request: Request, data: dict[str, str], sessions: Any, login: bool = False) -> bool:
    host = request.headers.get("host", "")
    origin = request.headers.get("origin", "")
    if not host or not origin:
        return False
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    local_host = str(request.app.state.config_service.safety_floor("network.engine_host")).lower()
    host_name = host.split(":", 1)[0].lower()
    try:
        binding = "login:" + request.cookies.get("csrf_seed", "") if login else _session_binding(
            sessions, request.cookies.get("session", ""))
    except AuthError:
        return False
    expected_csrf = _csrf_value(sessions, binding)
    return (host_name in {local_host, "localhost"} and parsed.hostname in {local_host, "localhost"}
            and parsed.scheme == request.url.scheme and parsed.netloc.lower() == host.lower()
            and not parsed.path and not parsed.query and not parsed.fragment and bool(
        data.get("csrf_token") and request.cookies.get("csrf") and
        hmac.compare_digest(expected_csrf.encode("ascii"), request.cookies["csrf"].encode("ascii")) and
        hmac.compare_digest(data["csrf_token"].encode("utf-8"), request.cookies["csrf"].encode("utf-8"))
    ))


def _answer_value(answer: Any, name: str, default: Any = "") -> Any:
    if isinstance(answer, dict):
        return answer.get(name, default)
    return getattr(answer, name, default)


def _released_answer(answer: Any, config: Any) -> dict[str, Any]:
    """Keep only fields rendered to the user; discard the original engine object."""
    raw_sources = _answer_value(answer, "sources", _answer_value(answer, "source_lines",
                                                                  _answer_value(answer, "evidence", []))) or []
    raw_choices = _answer_value(answer, "choices", []) or []
    period_value = _answer_value(answer, "period", None)
    if not isinstance(raw_sources, (list, tuple)):
        raw_sources = [raw_sources]
    if not isinstance(raw_choices, (list, tuple)):
        raw_choices = [raw_choices]
    if isinstance(period_value, (list, tuple)) and len(period_value) == 2:
        period = _text(config, "UI-PERIOD-RANGE", start=str(period_value[0]), end=str(period_value[1]))
    elif period_value is None:
        period = str(_answer_value(answer, "scope", ""))
    else:
        period = str(period_value)
    text = _answer_value(answer, "text", _answer_value(answer, "answer", ""))
    message_id = str(_answer_value(answer, "message_id", "") or "")
    if not text:
        text = _answer_value(answer, "message", "")
    if not text and message_id:
        text = _text(config, message_id)
    source_lines = []
    for item in raw_sources:
        measure = _answer_value(item, "measure", None)
        if measure is None:
            source_lines.append(str(item))
        else:
            tables = _answer_value(item, "tables", ()) or ()
            source_lines.append({
                "measure": str(measure), "source": str(_answer_value(item, "source", "")),
                "tables": [str(table) for table in tables], "period": str(_answer_value(item, "period", "")),
                "filters": str(_answer_value(item, "filters", "")), "read_at": str(_answer_value(item, "read_at", "")),
            })
    reading_time = _answer_value(answer, "reading_time", "")
    if not reading_time:
        reading_time = next((item["read_at"] for item in source_lines if isinstance(item, dict) and item["read_at"]),
                            _text(config, "UI-READING-TIME-UNKNOWN"))
    steps = str(_answer_value(answer, "steps", _answer_value(answer, "why", _answer_value(answer, "scope", ""))))
    checked_at = str(_answer_value(answer, "checked_at", "") or "")
    if checked_at:  # B5: when the binding proof was last measured (renewed at every refresh)
        steps = " ".join(part for part in (steps, _text(config, "UI-PROOF-CHECKED", at=checked_at)) if part)
    return {
        "text": str(text),
        "sources": source_lines,
        "period": period,
        "reading_time": str(reading_time),
        "steps": steps,
        "checked_at": checked_at,
        "choices": [str(item) for item in raw_choices],
        "message_id": message_id,  # a refusal shows its id next to the text (the admin can look it up)
        "release_id": str(_answer_value(answer, "release_id", "") or ""),  # the key of its release record; never rendered
    }


def create_app(config_service: Any, auth_store: Any, sessions: Any, answers: Answers,
               status_provider: StatusProvider | None = None, not_before: int | None = None, bootstrap: Any = None,
               admin: Any = None) -> FastAPI:
    """`not_before`: tokens issued earlier are refused (default: this process's start). Logout is remembered in memory only, so a
    restart must not let a logged-out token work again: everyone signs in again after a restart.
    `bootstrap` (auth_store.BootstrapManager): while no user exists, /first-run creates the first administrator with the one-time
    setup code from the owner-only token file. The code travels only in a POST body (never in a URL), is never logged, and
    works once (the manager deletes the file; a second admin is refused inside the creating transaction).
    `admin` (app_main.AdminKnowledge): the knowledge layer the admin pages show (admin_pages.py; None = no data source yet)."""
    started = int(time.time()) if not_before is None else int(not_before)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config_service = config_service
    limit = getattr(answers, "max_records", None)  # B7: one common limit for history turns and release records
    history: HistoryStore = MemoryHistory(int(limit) if isinstance(limit, int) else None, on_drop=getattr(answers, "forget", None))
    listen = getattr(answers, "on_drop", None)
    if callable(listen) and isinstance(history, MemoryHistory):
        listen(history.drop_release)
    app.state.history = history
    app.state.bound_port = None
    revoked_families: dict[tuple[str, int, int, str], int] = {}
    static_dir = Path(__file__).with_name("static")
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    def csrf_cookie(response: Response, value: str) -> None:
        response.set_cookie("csrf", value, httponly=False, samesite="strict", secure=False, path="/")

    def set_session(response: Response, token: str) -> None:
        response.set_cookie("session", token, httponly=True, samesite="strict", secure=False, path="/")

    def set_session_response(response: Response, token: str) -> None:
        set_session(response, token)
        csrf_cookie(response, _csrf_value(sessions, _session_binding(sessions, token)))
        response.delete_cookie("csrf_seed", path="/")

    def invalidate_session(token: str) -> None:
        claims = sessions.peek(token)
        family = (claims.principal_id, claims.session_generation, claims.issued_at, str(getattr(claims, "token_id", "")))
        lifetime = int(auth_store.cfg.get("auth.session_absolute_timeout_hours")) * 3600
        revoked_families[family] = claims.issued_at + lifetime

    def identity(request: Request, changing: bool = False) -> tuple[str, str]:
        token = request.cookies.get("session", "")
        now = int(time.time())
        for family, expiry in list(revoked_families.items()):
            if expiry <= now:
                revoked_families.pop(family, None)
        claims = sessions.peek(token)
        if int(claims.issued_at) < started:  # issued before this process started: possibly logged out before a restart
            raise AuthError("MSG-ACC-02", _text(config_service, "MSG-ACC-02"))
        family = (claims.principal_id, claims.session_generation, claims.issued_at, str(getattr(claims, "token_id", "")))
        if family in revoked_families:
            raise AuthError("MSG-ACC-02", _text(config_service, "MSG-ACC-02"))
        claims = auth_store.validate(token, for_password_change=changing)
        current_generation = auth_store.session_generation(claims.principal_id)
        verified = sessions.verify(token, current_generation=current_generation)
        return verified.principal_id, sessions.touch(token, current_generation=current_generation)

    def shell(nav: bool = True) -> dict[str, Any]:
        return _shell(config_service, nav)

    def response_html(body: str, status_code: int = 200) -> HTMLResponse:
        return HTMLResponse(body, status_code=status_code, headers={
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": _REFERRER_POLICY,
            "X-Frame-Options": "DENY", "Cache-Control": "no-store",
        })

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        expected_host = str(config_service.safety_floor("network.engine_host")).lower()
        host = request.headers.get("host", "")
        host_name, separator, host_port = host.partition(":")
        port_ok = app.state.bound_port is None or (separator and host_port == str(app.state.bound_port))
        if host_name.lower() not in {expected_host, "localhost"} or not port_ok:
            response: Response = _error_response(config_service, request, "UI-REQUEST-REFUSED", 400)
        else:
            response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", _REFERRER_POLICY)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    def first_run_open() -> bool:
        if bootstrap is None:
            return False
        try:
            return bool(bootstrap.required())
        except Exception:  # unreadable user store: no setup page (fail closed)
            return False

    def from_this_computer(request: Request) -> bool:
        client = request.client.host if request.client is not None else ""
        return client == str(config_service.safety_floor("network.engine_host"))

    def first_run_page(error_key: str | None = None, status_code: int = 200) -> HTMLResponse:
        seed = secrets.token_urlsafe(32)
        csrf = _csrf_value(sessions, "login:" + seed)
        cat = _catalog(config_service, ("UI-SETUP-CODE", "UI-USERNAME", "UI-NEW-PASSWORD", "UI-CONFIRM-PASSWORD", "UI-CREATE-ADMIN"))
        data: dict[str, Any] = {
            "title": _text(config_service, "UI-FIRST-RUN"), "action": "/first-run", "csrf_token": csrf,
            "where": _text(config_service, "UI-FIRST-RUN-WHERE", path=str(getattr(bootstrap, "token_path", ""))),
            "autocomplete": {"setup_code": "off", "username": "username", "password": "new-password", "confirm": "new-password"},
        }
        if error_key is not None:
            data["error_card"] = _error_card(config_service, error_key)
        result = response_html(render_first_admin(data, cat, shell(False)), status_code)
        csrf_cookie(result, csrf)
        result.set_cookie("csrf_seed", seed, httponly=True, samesite="strict", secure=False, path="/")
        return result

    @app.get("/first-run")
    async def first_run(request: Request) -> Response:
        if not first_run_open():
            return RedirectResponse("/login", status_code=303)
        if not from_this_computer(request) or request.url.query:
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        return first_run_page()

    @app.post("/first-run")
    async def first_run_submit(request: Request) -> Response:
        if not first_run_open():
            return _error_response(config_service, request, "UI-FIRST-RUN-DONE", 409)
        if not from_this_computer(request) or request.url.query:
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, data, sessions, login=True):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        username = data.get("username", "").strip()
        password = data.get("password", "")
        if not username or not hmac.compare_digest(password.encode("utf-8"), data.get("confirm", "").encode("utf-8")):
            return first_run_page("UI-FIRST-RUN-FAILED", 400)
        try:
            await run_in_threadpool(bootstrap.create_first_admin, data.get("setup_code", ""), username, password)
        except AuthError:
            return first_run_page("UI-FIRST-RUN-FAILED", 400)  # wrong, used or expired code, or password rule: no detail
        result = RedirectResponse("/login", status_code=303)
        result.delete_cookie("csrf_seed", path="/")
        result.delete_cookie("csrf", path="/")
        return result

    @app.get("/")
    async def start_page(request: Request) -> Response:
        """The plain address: first-run while no user exists, else the chat for a signed-in user, else the sign-in page."""
        if first_run_open():
            return RedirectResponse("/first-run", status_code=303)
        try:
            identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        return RedirectResponse("/chat", status_code=303)

    @app.exception_handler(StarletteHTTPException)
    async def friendly_error(request: Request, exc: StarletteHTTPException) -> Response:
        """Unknown address: a plain page with a link to the start; other framework errors: the general refusal card."""
        if exc.status_code == 404:
            body = '<section><h1>{}</h1><p><a href="/">{}</a></p></section>'.format(
                _escape(_text(config_service, "UI-PAGE-NOT-FOUND")), _escape(_text(config_service, "UI-GO-START")))
            return response_html(render_app_shell(shell(False), body), 404)
        return _error_response(config_service, request, "UI-REQUEST-REFUSED", exc.status_code)

    @app.get("/login")
    async def login_page(request: Request) -> Response:
        if first_run_open():
            return RedirectResponse("/first-run", status_code=303)
        seed = secrets.token_urlsafe(32)
        csrf = _csrf_value(sessions, "login:" + seed)
        cat = _catalog(config_service, ("UI-USERNAME", "UI-PASSWORD", "UI-SIGN-IN"))
        data = {"title": _text(config_service, "UI-SIGN-IN"), "action": "/login", "csrf_token": csrf,
                "autocomplete": {"username": "username", "password": "current-password"}}
        result = response_html(render_login(data, cat, shell(False)))
        csrf_cookie(result, csrf)
        result.set_cookie("csrf_seed", seed, httponly=True, samesite="strict", secure=False, path="/")
        return result

    @app.post("/login")
    async def login_submit(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, data, sessions, login=True):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        try:
            token = await run_in_threadpool(auth_store.sign_in, data.get("username", ""), data.get("password", ""))
            claims = sessions.peek(token)
            must_change = auth_store.must_change_password(claims.principal_id)
        except AuthError:
            seed = secrets.token_urlsafe(32)
            csrf = _csrf_value(sessions, "login:" + seed)
            cat = _catalog(config_service, ("UI-USERNAME", "UI-PASSWORD", "UI-SIGN-IN"))
            info = {"title": _text(config_service, "UI-SIGN-IN"), "action": "/login", "csrf_token": csrf,
                    "autocomplete": {"username": "username", "password": "current-password"},
                    "errors": {"password": _text(config_service, "UI-LOGIN-FAILED")},
                    "error_card": _error_card(config_service, "UI-LOGIN-FAILED")}
            result = response_html(render_login(info, cat, shell(False)), 401)
            csrf_cookie(result, csrf)
            result.set_cookie("csrf_seed", seed, httponly=True, samesite="strict", secure=False, path="/")
            return result
        target = "/password-change" if must_change else "/chat"
        result = RedirectResponse(target, status_code=303)
        set_session_response(result, token)
        return result

    @app.get("/password-change")
    async def password_change_page(request: Request) -> Response:
        try:
            _principal, token = identity(request, changing=True)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        csrf = _csrf_value(sessions, _session_binding(sessions, token))
        data = {"title": _text(config_service, "UI-PASSWORD-CHANGE"), "action": "/password-change",
                "csrf_token": csrf, "autocomplete": {"current_password": "current-password",
                                                        "password": "new-password", "confirm": "new-password"}}
        cat = _catalog(config_service, ("UI-CURRENT-PASSWORD", "UI-NEW-PASSWORD", "UI-CONFIRM-PASSWORD", "UI-CHANGE-PASSWORD"))
        result = response_html(render_password_change(data, cat, shell(False)))
        csrf_cookie(result, _csrf_value(sessions, _session_binding(sessions, token)))
        set_session(result, token)
        return result

    @app.post("/password-change")
    async def password_change_submit(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        token = request.cookies.get("session", "")
        try:
            if not hmac.compare_digest(data.get("password", "").encode("utf-8"), data.get("confirm", "").encode("utf-8")):
                return _error_response(config_service, request, "UI-PASSWORD-CHANGE-FAILED", 400)
            auth_store.change_password_with_token(token, data.get("current_password", ""), data.get("password", ""))
        except AuthError:
            return _error_response(config_service, request, "UI-PASSWORD-CHANGE-FAILED", 400)
        return RedirectResponse("/chat", status_code=303)

    @app.post("/logout")
    async def logout(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        if request.cookies.get("session"):
            try:
                identity(request)
                invalidate_session(request.cookies["session"])
            except AuthError:
                pass
        result = RedirectResponse("/login", status_code=303)
        result.delete_cookie("session", path="/")
        result.delete_cookie("csrf", path="/")
        result.delete_cookie("csrf_seed", path="/")
        return result

    def csrf_field(request: Request) -> str:
        value = request.cookies.get("csrf", "")
        return '<input type="hidden" name="csrf_token" value="{}">'.format(_escape(value))

    def shown_question(principal_id: str, question: str) -> str:
        """The question cleaned with the names hidden NOW (the answer service decides); a failing check shows the hidden label."""
        clean = getattr(answers, "shown_question", None)
        if not callable(clean):
            return question
        try:
            return str(clean(principal_id, question))
        except Exception:
            return _text(config_service, "MSG-KRP-HIDDEN-FIELD")

    def chat_body(request: Request, principal_id: str, current: str = "", oob: bool = False) -> str:
        """Every turn is checked again on every display (`can_release`), the turn just answered included."""
        chats = []
        for ident, conv in history.for_principal(principal_id):
            label = shown_question(principal_id, conv.turns[-1].question) if conv.turns else _text(config_service, "UI-NEW-CONVERSATION")
            chats.append('<li><a href="/chat?conversation_id={}">{}</a></li>'.format(ident, _escape(label)))
        transcript = []
        conv = history.owned(principal_id, current) if current else None
        if conv:
            for turn in conv.turns:
                release_check = getattr(answers, "can_release", None)
                try:
                    released = callable(release_check) and bool(release_check(principal_id, turn.answer))
                except Exception:
                    released = False
                question = shown_question(principal_id, turn.question)
                if released:
                    transcript.append(_answer_html(question, turn.answer, config_service, current,
                                                   request.cookies.get("csrf", "")))
                else:
                    transcript.append("<article><p>{}</p><p>{}</p></article>".format(
                        _escape(question), _escape(_text(config_service, "UI-ANSWER-NO-LONGER-AVAILABLE"))))
        if oob:
            oob_id = '<input id="conversation-id" name="conversation_id" value="{}" hx-swap-oob="outerHTML">'.format(_escape(current))
            oob_history = '<ul id="history-list" hx-swap-oob="innerHTML">{}</ul>'.format("".join(chats))
            return "".join(transcript) + oob_id + oob_history
        csrf = csrf_field(request)
        question = ('<form method="post" action="/ask" hx-post="/ask" hx-target="#answer" hx-swap="innerHTML">' + csrf +
                    '<input id="conversation-id" type="hidden" name="conversation_id" value="{}">'.format(_escape(current)) +
                    '<label for="question">{}</label><textarea id="question" name="question" required></textarea>'
                    '<button type="submit">{}</button></form>'.format(
                        _escape(_text(config_service, "UI-QUESTION")), _escape(_text(config_service, "UI-ASK"))))
        logout_form = '<form method="post" action="/logout">{}<button type="submit">{}</button></form>'.format(
            csrf, _escape(_text(config_service, "UI-LOGOUT")))
        script = ('<script src="/static/htmx.min.js" defer></script><script src="/static/htmx-errors.js" defer></script>'
                  + _COPY_SCRIPT)
        body = '<link rel="stylesheet" href="/static/chat.css"><div class="chat-layout"><aside><h2>{}</h2><ul id="history-list">{}</ul><a href="/chat">{}</a>{}</aside>'
        body += '<section><div id="answer">{}</div>{}</section></div>{}'
        return body.format(_escape(_text(config_service, "UI-HISTORY")), "".join(chats),
                           _escape(_text(config_service, "UI-NEW-CONVERSATION")), logout_form,
                           "".join(transcript), question, script)

    @app.get("/chat")
    async def chat_page(request: Request) -> Response:
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        requested = request.query_params.get("conversation_id", "")
        current = requested if history.owned(principal, requested) else ""
        body = chat_body(request, principal, current)
        navigation = shell()
        if callable(getattr(auth_store, "is_admin", None)) and auth_store.is_admin(principal):
            navigation["navigation"].append({"href": "/admin", "label": _text(config_service, "UI-ADMIN")})
        result = response_html(render_app_shell(navigation, body))
        set_session(result, token)
        return result

    @app.post("/ask")
    async def ask(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        try:
            principal, token = identity(request)
        except AuthError:
            if request.headers.get("hx-request", "").lower() == "true":
                return Response(status_code=204, headers={"HX-Redirect": "/login"})
            return RedirectResponse("/login", status_code=303)
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        ident = data.get("conversation_id", "")
        conv = history.owned(principal, ident) if ident else None
        if ident and conv is None:
            return _error_response(config_service, request, "UI-CONVERSATION-NOT-FOUND", 404)
        question = data.get("question", "").strip()
        question_limit = int(_ui_setting(config_service, "web", "max_question_chars"))
        if not question:
            return _error_response(config_service, request, "UI-QUESTION-EMPTY", 422)
        if len(question) > question_limit:
            return _error_response(config_service, request, "UI-QUESTION-TOO-LONG", 413, limit=question_limit)
        if conv is None:
            ident = history.create(principal)
            conv = history.owned(principal, ident)
        try:
            raw_answer = await run_in_threadpool(answers.ask, principal, ident, question)
            answer = _released_answer(raw_answer, config_service)
        except Exception as error:
            reference = secrets.token_hex(8)
            frame = traceback.extract_tb(error.__traceback__)[-1] if error.__traceback__ else None
            logging.getLogger(__name__).error("Answer request failed ref=%s type=%s at=%s:%s", reference,
                                              type(error).__name__, frame.name if frame else "unknown",
                                              frame.lineno if frame else "unknown")
            return _error_response(config_service, request, "UI-ANSWER-FAILED", 500, reference=reference)
        if not history.append(principal, ident, Turn(question, answer)):
            return _error_response(config_service, request, "UI-CONVERSATION-NOT-FOUND", 404)
        is_htmx = _is_htmx(request)
        result = response_html(chat_body(request, principal, ident, oob=True) if is_htmx else
                               render_app_shell(shell(), chat_body(request, principal, ident)))
        set_session_response(result, token)
        return result

    @app.get("/status")
    async def status(request: Request) -> Response:
        try:
            _principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        unknown = _text(config_service, "UI-UNKNOWN")
        snapshot: Any = {}
        if status_provider is not None:
            try:
                snapshot = await run_in_threadpool(status_provider.get_status, _principal)
            except Exception:
                snapshot = {}
        sources = []
        for source in _answer_value(snapshot, "sources", ()) or ():
            sources.append({
                "source": str(_answer_value(source, "source", _answer_value(source, "name", unknown))),
                "refresh_health": _text(config_service, "UI-SOURCE-STATUS",
                                         health=str(_answer_value(source, "health", unknown)),
                                         last_reading_time=str(_answer_value(source, "last_reading_time", unknown))),
            })
        data = {"title": _text(config_service, "UI-STATUS"), "sources": sources,
                "engine_state": str(_answer_value(snapshot, "engine", unknown)),
                "model_state": str(_answer_value(snapshot, "model", unknown))}
        catalog = _catalog(config_service, ("UI-REFRESH-HEALTH", "UI-ENGINE-STATE", "UI-MODEL-STATE"))
        result = response_html(render_status(data, catalog, shell()))
        set_session_response(result, token)
        return result

    from autorag.ui import admin_pages  # late import: admin_pages uses this module's helpers

    admin_pages.register(app, admin_pages.AdminContext(
        config_service, auth_store, sessions, identity, lambda body, code: response_html(render_app_shell(shell(), body), code),
        set_session_response, from_this_computer, admin))
    return app


_COPY_SCRIPT = '<script src="/static/copy-details.js" defer></script>'


def _escape(value: Any) -> str:
    from html import escape
    return escape(str(value), quote=True)


def _error_card(config: Any, message_key: str, *, script: bool = True, **values: Any) -> str:
    """`script=False` for a card swapped into the chat page, which already loads copy-details.js (no second click handler)."""
    message = _text(config, message_key, **values)
    return ('<section class="error-card" role="alert"><h1>{}</h1><p>{}</p>'
            '<h2>{}</h2><p>{}</p><h2>{}</h2><p>{}</p>'
            '<button type="button" data-copy-details="{}" data-copied="{}">{}</button>'
            '<span aria-live="polite"></span></section>' + (_COPY_SCRIPT if script else '')).format(
                _escape(_text(config, "UI-ERROR-TITLE")), _escape(message),
                _escape(_text(config, "UI-ERROR-WHY")), _escape(_text(config, "UI-ERROR-WHY-GENERIC")),
                _escape(_text(config, "UI-ERROR-NEXT")), _escape(_text(config, "UI-ERROR-NEXT-GENERIC")),
                _escape(message), _escape(_text(config, "UI-COPIED")), _escape(_text(config, "UI-COPY-DETAILS")))


def _is_htmx(request: Request | None) -> bool:
    return request is not None and request.headers.get("hx-request", "").lower() == "true"


def _error_response(config: Any, request: Request | None, message_key: str, status_code: int, **values: Any) -> HTMLResponse:
    """WO-APP5 point 5: an htmx request gets the card alone (static/htmx-errors.js lets htmx swap a 4xx/5xx into #answer); any other
    request (no JavaScript) gets a full page with the card. Text is escaped in `_error_card` either way."""
    if _is_htmx(request):
        return HTMLResponse(_error_card(config, message_key, script=False, **values), status_code=status_code)
    page = render_app_shell(_shell(config), _error_card(config, message_key, **values))
    return HTMLResponse(page, status_code=status_code)


def _shell(config: Any, nav: bool = True) -> dict[str, Any]:
    title = _text(config, "UI-APP-TITLE")
    links = ([{"href": "/chat", "label": _text(config, "UI-CHAT")},
              {"href": "/status", "label": _text(config, "UI-STATUS")}] if nav else [])
    return {"app_title": title, "navigation": links}


def _answer_html(question: str, answer: Any, config: Any, conversation_id: str = "", csrf: str = "") -> str:
    source = _answer_value(answer, "sources", _answer_value(answer, "source_lines", [])) or []
    period = _answer_value(answer, "period", "")
    reading_time = _answer_value(answer, "reading_time", "")
    steps = _answer_value(answer, "steps", _answer_value(answer, "why", ""))
    choices = _answer_value(answer, "choices", []) or []
    message_id = str(_answer_value(answer, "message_id", "") or "")
    id_html = '<p class="message-id"><code>{}</code></p>'.format(_escape(message_id)) if message_id else ""
    details = "".join("<li>{}</li>".format(_escape(_text(config, "UI-SOURCE-LINE",
        measure=item.get("measure", ""), source=item.get("source", ""), tables=", ".join(item.get("tables", [])),
        period=item.get("period", ""), filters=item.get("filters", ""), read_at=item.get("read_at", ""))
        if isinstance(item, dict) else item)) for item in source)
    choice_html = "".join(('<form method="post" action="/ask" hx-post="/ask" hx-target="#answer" hx-swap="innerHTML">'
                           '<input type="hidden" name="csrf_token" value="{}">'
                           '<input type="hidden" name="conversation_id" value="{}">'
                           '<button type="submit" name="question" value="{}">{}</button></form>').format(
                               _escape(csrf), _escape(conversation_id), _escape(item), _escape(item)) for item in choices)
    return ('<article><p>{}</p><h2>{}</h2><p>{}</p>{}<p>{} {}</p><p>{} {}</p>'
            '<h3>{}</h3><ul>{}</ul><details><summary>{}</summary><p>{}</p></details>{}</article>').format(
                _escape(question), _escape(_text(config, "UI-ANSWER")),
                _escape(_answer_value(answer, "text", _answer_value(answer, "answer", ""))), id_html,
                _escape(_text(config, "UI-PERIOD")), _escape(period),
                _escape(_text(config, "UI-READING-TIME")), _escape(reading_time),
                _escape(_text(config, "UI-SOURCES")), details,
                _escape(_text(config, "UI-WHY")), _escape(steps), choice_html)


def serve(app: FastAPI, port: int, host: str | None = None, *, listener: Any = None) -> None:
    """`listener` = the socket the network guard already bound for this port (`EgressGuard.open_web_listener`)."""
    bind_host = str(app.state.config_service.safety_floor("network.engine_host"))
    if host is not None and host != bind_host:
        raise ValueError(_text(app.state.config_service, "UI-BIND-LOCAL-ONLY"))
    app.state.bound_port = port
    if listener is None:
        uvicorn.run(app, host=bind_host, port=port, access_log=False)
    else:
        uvicorn.Server(uvicorn.Config(app, host=bind_host, port=port, access_log=False)).run(sockets=[listener])
