"""Loopback-only login and chat web adapter for the existing AutoRAG services."""
from __future__ import annotations

import asyncio
import contextvars
import collections
import contextlib
import hmac
import hashlib
import inspect
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import parse_qs, urlsplit

import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
import uvicorn
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from autorag.engine import app_sources, app_update
from autorag.engine import layer_learn
from autorag.engine.ai_path import AiStopped, admin_choice
from autorag.engine.ai_path import setting as ai_setting
from autorag.engine.ai_reasons import THOUGHTS_NOT_CHECKED
from autorag.engine.answer_loop import LEVELS as THINKING_LEVELS
from autorag.engine.answer_verifier import grouped_thousands
from autorag.engine.auth_session import AuthError
from autorag.engine.config import ConfigError
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.periods import included_days
from autorag.ui.pages import render_first_admin, render_login, render_password_change, render_status
from autorag.ui.manual_page import help_section, render_manual
from autorag.ui.render import render_app_shell
from autorag.tools.config_loader import own_copy, shared_yaml


# Not "no-referrer": with it Chromium sends "Origin: null" on form posts, which _post_is_same_origin refuses.
_REFERRER_POLICY = "same-origin"


class Answers(Protocol):
    def ask(self, principal_id: str, conversation_id: str, question: str, *, search_documents: bool = False) -> Any: ...


class StatusProvider(Protocol):
    def get_status(self, principal_id: str) -> Any: ...


@dataclass
class Turn:
    question: str
    answer: Any
    created_at: str = ""
    feedback: str = ""
    feedback_note: str = ""
    retry_question: str = ""
    ordinal: int = 0


@dataclass
class Conversation:
    owner: str
    turns: list[Turn] = field(default_factory=list)
    title: str = ""
    created_at: str = ""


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


class PersistentHistory:
    """One-row-per-turn chat history in the existing authentication database."""

    def __init__(self, db_path: Path, max_turns: int, retention_days: int, busy_timeout: float,
                 on_drop: Callable[[str, str], None] | None = None) -> None:
        self.path = Path(db_path)
        self._max = int(max_turns)
        self._retention = int(retention_days)
        self._busy_timeout = float(busy_timeout)
        self._on_drop = on_drop
        self._lock = threading.RLock()
        self._removed: dict[str, int] = {}
        with self._connect() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS chat_turns (conversation_id TEXT NOT NULL, owner TEXT NOT NULL, ordinal INTEGER NOT NULL, question TEXT NOT NULL, retry_question TEXT NOT NULL DEFAULT '', answer TEXT NOT NULL, created_at TEXT NOT NULL, conversation_created_at TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', feedback TEXT NOT NULL DEFAULT '', feedback_note TEXT NOT NULL DEFAULT '', PRIMARY KEY (conversation_id, ordinal))")
            columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(chat_turns)")}
            if "retry_question" not in columns:
                connection.execute("ALTER TABLE chat_turns ADD COLUMN retry_question TEXT NOT NULL DEFAULT ''")
            if "conversation_created_at" not in columns:
                connection.execute("ALTER TABLE chat_turns ADD COLUMN conversation_created_at TEXT NOT NULL DEFAULT ''")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=self._busy_timeout)
        connection.row_factory = sqlite3.Row
        return connection

    def _prune(self, connection: sqlite3.Connection, principal_id: str) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self._retention)).isoformat()
        expired = connection.execute("SELECT answer FROM chat_turns WHERE owner = ? AND created_at < ?", (principal_id, cutoff)).fetchall()
        removed = len(expired)
        connection.execute("DELETE FROM chat_turns WHERE owner = ? AND created_at < ?", (principal_id, cutoff))
        ranked = connection.execute("SELECT conversation_id, ordinal, answer FROM chat_turns WHERE owner = ? ORDER BY created_at DESC, conversation_id DESC, ordinal DESC", (principal_id,)).fetchall()
        old = ranked[self._max:]
        for row in [*expired, *old]:
            if self._on_drop:
                try:
                    answer = json.loads(row["answer"])
                    release_id = str(answer.get("release_id", "")) if isinstance(answer, dict) else ""
                    if release_id:
                        self._on_drop(principal_id, release_id)
                except Exception:
                    pass
        connection.executemany("DELETE FROM chat_turns WHERE conversation_id = ? AND ordinal = ?", [(r["conversation_id"], r["ordinal"]) for r in old])
        if removed:
            self._removed[principal_id] = self._removed.get(principal_id, 0) + int(removed)

    def take_removed(self, principal_id: str) -> int:
        with self._lock:
            return self._removed.pop(principal_id, 0)

    def create(self, principal_id: str) -> str:
        return secrets.token_urlsafe(24)

    def owned(self, principal_id: str, ident: str) -> Conversation | None:
        try:
            with self._connect() as connection:
                self._prune(connection, principal_id)
                rows = connection.execute("SELECT ordinal, question, retry_question, answer, created_at, conversation_created_at, title, feedback, feedback_note FROM chat_turns WHERE owner = ? AND conversation_id = ? ORDER BY ordinal", (principal_id, ident)).fetchall()
            if not rows:
                return None
            turns = [Turn(str(row["question"]), json.loads(row["answer"]), str(row["created_at"]), str(row["feedback"]), str(row["feedback_note"]), str(row["retry_question"]), int(row["ordinal"])) for row in rows]
            return Conversation(principal_id, turns, str(rows[-1]["title"]), str(rows[0]["conversation_created_at"] or rows[0]["created_at"]))
        except (sqlite3.Error, ValueError, TypeError, json.JSONDecodeError):
            return None

    def for_principal(self, principal_id: str) -> list[tuple[str, Conversation]]:
        try:
            with self._connect() as connection:
                self._prune(connection, principal_id)
                ids = connection.execute("SELECT conversation_id, MAX(ordinal) AS last_turn FROM chat_turns WHERE owner = ? GROUP BY conversation_id ORDER BY MAX(created_at) DESC", (principal_id,)).fetchall()
            result = []
            for row in ids:
                conversation = self.owned(principal_id, str(row["conversation_id"]))
                if conversation is not None:
                    result.append((str(row["conversation_id"]), conversation))
            return result
        except sqlite3.Error:
            return []

    def append(self, principal_id: str, ident: str, turn: Turn) -> bool:
        stamp = turn.created_at or datetime.now(timezone.utc).isoformat()
        title = turn.question
        try:
            answer = json.dumps(turn.answer, ensure_ascii=False, separators=(",", ":"))
            with self._lock, self._connect() as connection:
                owner = connection.execute("SELECT owner FROM chat_turns WHERE conversation_id = ? LIMIT 1", (ident,)).fetchone()
                if owner is not None and not hmac.compare_digest(str(owner["owner"]).encode(), principal_id.encode()):
                    return False
                ordinal_row = connection.execute("SELECT MAX(ordinal) FROM chat_turns WHERE owner = ? AND conversation_id = ?", (principal_id, ident)).fetchone()
                ordinal = (ordinal_row[0] or 0) + 1
                previous = connection.execute("SELECT title FROM chat_turns WHERE owner = ? AND conversation_id = ? ORDER BY ordinal LIMIT 1", (principal_id, ident)).fetchone()
                first = connection.execute("SELECT conversation_created_at, created_at FROM chat_turns WHERE owner = ? AND conversation_id = ? ORDER BY ordinal LIMIT 1", (principal_id, ident)).fetchone()
                conversation_stamp = str((first[0] or first[1]) if first else stamp)
                connection.execute("INSERT INTO chat_turns (conversation_id, owner, ordinal, question, retry_question, answer, created_at, conversation_created_at, title) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (ident, principal_id, ordinal, turn.question, turn.retry_question or turn.question, answer, stamp, conversation_stamp, str(previous[0]) if previous else title))
                self._prune(connection, principal_id)
                turn.ordinal = ordinal
            return True
        except (sqlite3.Error, TypeError, ValueError):
            return False

    def rename(self, principal_id: str, ident: str, title: str) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute("UPDATE chat_turns SET title = ? WHERE owner = ? AND conversation_id = ?", (title.strip(), principal_id, ident)).rowcount > 0
        except sqlite3.Error:
            return False

    def delete(self, principal_id: str, ident: str) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute("DELETE FROM chat_turns WHERE owner = ? AND conversation_id = ?", (principal_id, ident)).rowcount > 0
        except sqlite3.Error:
            return False

    def rate(self, principal_id: str, ident: str, ordinal: int, vote: str, note: str) -> bool:
        try:
            with self._connect() as connection:
                return connection.execute("UPDATE chat_turns SET feedback = ?, feedback_note = ? WHERE owner = ? AND conversation_id = ? AND ordinal = ?", (vote, note, principal_id, ident, ordinal)).rowcount > 0
        except sqlite3.Error:
            return False

    def feedback_rows(self) -> list[tuple[str, str, str, str]]:
        try:
            with self._connect() as connection:
                rows = connection.execute("SELECT question, feedback, feedback_note, created_at FROM chat_turns WHERE feedback <> '' ORDER BY created_at DESC").fetchall()
            return [(str(row["question"]), str(row["feedback"]), str(row["feedback_note"]), str(row["created_at"])) for row in rows]
        except sqlite3.Error:
            return []


def _text(config: Any, key: str, **values: Any) -> str:
    """The catalogue text of `key` (settings catalogue first, then the proposal file). A missing or broken text never breaks a
    page: the id itself is shown and the missing id is logged (ids only, no values)."""
    try:
        return str(config.get_message(key, **values))
    except (KeyError, ConfigError):
        pass
    try:
        path = Path(__file__).with_name("strings.proposal.yaml")
        catalogue = shared_yaml(path)  # parsed once per file content; a changed file applies on the next call
        if isinstance(catalogue, dict) and key in catalogue:
            return str(catalogue[key]).format(**values)
    except (OSError, yaml.YAMLError, KeyError, IndexError, ValueError):
        pass
    logging.getLogger(__name__).error("ui_text_missing key=%s", key)
    return key


def _step_facts(config: Any, sources: Any, knowledge: Any, model: Any, update: Any, publish_state: Any, publish_readiness: Any, principal: str) -> dict[str, dict[str, Any]]:
    source_id = str(sources.active_id() or "") if sources is not None else ""
    selected = bool(source_id and set(sources.selected_for(source_id)) - {app_sources.NO_TABLES_SELECTED})
    built = knowledge is not None and knowledge.store.active_generation() is not None
    try:
        build_record = sources.state() if sources is not None and callable(getattr(sources, "state", None)) else {}
    except Exception:
        build_record = {}
    if not isinstance(build_record, dict):
        build_record = {}
    build_succeeded = build_record.get("state") == "ready"
    build_ok = built and build_succeeded and not bool(getattr(sources, "pending_source_change", False)) \
        and not bool(knowledge.review(principal).get("open"))
    model_info = model.snapshot() if model is not None else {}
    model_state, ai_on = str(model_info.get("state", "")), bool(admin_choice(config, "answers_questions"))
    model_ready = model_state == "ready"
    ai_status = "working" if model_state == "starting" else "problem" if model_state == "failed" else None
    ai_reason = model_info.get("reason_id") or ("UI-ADMIN-MODEL-STATE-STARTING" if model_state == "starting" else
        "UI-SETUP-MODEL-SWITCHED-OFF" if model_ready else "UI-SETUP-MODEL-HELP")
    try:
        readiness = publish_readiness() if callable(publish_readiness) else None
    except Exception:
        readiness = None
    try:
        publication = publish_state.snapshot() if publish_state is not None else None
    except Exception:
        publication = None
    ready = readiness if isinstance(readiness, dict) else {}
    published = publication if isinstance(publication, dict) else {}
    check_reason = (published.get("checks") or {}).get("step_4a", {}).get("reason", "")
    publish_reason = published.get("reason", "") or ("w2.screen.reason.publish_missing" if publish_state is not None and publish_readiness is not None else "UI-SETUP-NOT-READY")
    return {
        "ai": {"done": model_ready and ai_on, "state": ai_status, "reason": ai_reason},
        "data": {"done": selected, "reason": "UI-SETUP-DATA-TABLES" if source_id else "UI-SETUP-DATA-HELP"},
        "build": {"done": build_ok, "state": "problem" if build_record.get("state") == "failed" else
                  "working" if build_record.get("state") == "running" else None,
                  "reason": (build_record.get("reason") or "UI-SOURCE-BUILD-FAILED")
                  if build_record.get("state") == "failed" else
                  build_record.get("step_text") if build_record.get("state") == "running" else
                  "UI-SETUP-CONFIRM-HELP" if built else "UI-SETUP-BUILD-HELP"},
        "check": {"done": publish_readiness is not None and ready.get("step_4a") is True, "reason": check_reason or ("w2.screen.reason.check_missing" if publish_readiness is not None else "UI-SETUP-NOT-READY")},
        "updates": {"done": publish_readiness is not None and ready.get("update_succeeded") is True, "free": build_ok and ready.get("update_succeeded") is True, "reason": "w2.screen.reason.update_missing" if publish_readiness is not None else "UI-SETUP-NOT-READY"},
        "publish": {"done": publish_state is not None and published.get("published") is True,
                    "reason": "UI-SETUP-READY" if published.get("published") is True else
                             "w2.screen.reason.no_user_rights" if ready.get("user_with_rights") is False else publish_reason},
    }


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
        return own_copy(shared_yaml(Path(__file__).with_name("settings.proposal.yaml"))[section][key])


def _setting_default(config: Any, section: str, key: str) -> Any:
    value = _ui_setting(config, section, key)
    return value.get("default") if isinstance(value, dict) else value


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


def _period_words(config: Any, start: str, end: str) -> str:
    """The query's half-open period as the days that are in it; one day is named once."""
    try:
        first, last = included_days(start, end)
    except ValueError:  # not ISO dates: say nothing rather than a wrong day
        return ""
    shown = first if first == last else _text(config, "UI-PERIOD-RANGE", start=first, end=last)
    return _readable_days(config, shown)


_ISO_DAY = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?![\dT:])")


def _readable_days(config: Any, value: str) -> str:
    """"2025-03-01 - 2025-03-31" -> "1 Mar 2025 - 31 Mar 2025"; one day twice is named once. Which days are meant is not
    decided here (engine/periods.py); only their writing changes."""
    months = _text(config, "UI-MONTHS").split()

    def day(found: Any) -> str:
        month = int(found[2])
        if len(months) != 12 or not 1 <= month <= 12:
            return found[0]
        return "{} {} {}".format(int(found[3]), months[month - 1], found[1])

    return re.sub(r"(\d{1,2} \S+ \d{4}) - \1(?!\d)", r"\1", _ISO_DAY.sub(day, value))


def _local_time(config: Any, value: str) -> str:
    """An ISO time stamp as this computer's local date and time; anything else stays as written."""
    try:
        moment = datetime.fromisoformat(value) if "T" in value else None
    except ValueError:
        moment = None
    if moment is None:
        return value
    local = moment.astimezone() if moment.tzinfo else moment
    return _text(config, "UI-DATE-TIME", date=_readable_days(config, local.date().isoformat()), time=local.strftime(_text(config, "UI-TIME")))


def _choice(item: Any) -> dict[str, str]:
    """One button: what it shows and the question it sends (a plain string is both)."""
    value = str(_answer_value(item, "value", item))
    return {"label": str(_answer_value(item, "label", value)), "value": value}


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
        period = _period_words(config, str(period_value[0]), str(period_value[1]))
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
        reading_time = next((item["read_at"] for item in source_lines if isinstance(item, dict) and item["read_at"]), "")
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
        "choices": [_choice(item) for item in raw_choices],
        "row_limited": bool(_answer_value(answer, "row_limited", False)),
        "amounts": [str(item) for item in _answer_value(answer, "amount_labels", _answer_value(answer, "amounts", ())) or ()],
        "message_id": message_id,  # a refusal shows its id next to the text (the admin can look it up)
        "release_id": str(_answer_value(answer, "release_id", "") or ""),  # the key of its release record; never rendered
        "note_texts": [str(item) for item in (_answer_value(answer, "note_texts", ()) or ()) if str(item)],
        "day_notice": str(_answer_value(answer, "day_notice", "") or ""),
        "read_note": str(_answer_value(answer, "read_note", "") or ""),
        "exact_values": [str(item) for item in _answer_value(answer, "exact_values", ()) or ()],
        # ai-wire W3: the asking user's own history only (the turn is kept per user); never logged or audited
        "thoughts": str(_answer_value(answer, "thoughts", "") or ""),
        "thoughts_note": str(_answer_value(answer, "thoughts_note", "") or ""),
        "ai_steps": int(_answer_value(answer, "ai_steps", 0) or 0),
        "ai_model": str(_answer_value(answer, "ai_model", "") or ""),
    }


def create_app(config_service: Any, auth_store: Any, sessions: Any, answers: Answers,
               status_provider: StatusProvider | None = None, not_before: int | None = None, bootstrap: Any = None,
               admin: Any = None, sources: Any = None, update_service: Any = None, model_service: Any = None,
               publish_state: Any = None, publish_readiness: Callable[[], dict[str, bool]] | None = None,
               build_review: Any = None) -> FastAPI:
    """`not_before`: tokens issued earlier are refused (default: this process's start). Logout is remembered in memory only, so a
    restart must not let a logged-out token work again: everyone signs in again after a restart.
    `bootstrap` (auth_store.BootstrapManager): while no user exists, /first-run creates the first administrator with the one-time
    setup code from the owner-only token file. The code travels only in a POST body (never in a URL), is never logged, and
    works once (the manager deletes the file; a second admin is refused inside the creating transaction).
    `admin` (app_main.AdminKnowledge): the knowledge layer the admin pages show (admin_pages.py; None = no data source yet)."""
    started = int(time.time()) if not_before is None else int(not_before)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config_service = config_service
    app.state.status_provider = status_provider
    if sources is not None and callable(publish_readiness):
        readiness_now = publish_readiness

        def guarded_readiness() -> dict[str, bool]:
            facts = dict(readiness_now())
            if getattr(sources, "pending_source_change", False):
                facts["data_built_read"] = False
            return facts

        publish_readiness = guarded_readiness
    app.state.publish_state = publish_state
    app.state.publish_readiness = publish_readiness  # read by the publish page of setup_pages
    if build_review is None and getattr(sources, "data_root", None) is not None:  # the pages of the new Build read its run directory
        from autorag.engine.build_review_service import BuildReviewService
        def examples_shown() -> int:
            found = _ui_setting(config_service, "build_review", "example_count")  # the proposal file gives the whole entry
            return int(found["default"] if isinstance(found, dict) else found)

        build_review = BuildReviewService(
            sources.data_root, svc=config_service, example_count=examples_shown,
            knowledge=lambda: app.state.admin_context.knowledge,
            copy_again=lambda accept: sources.start_build(accept_unaligned=accept),
            running=lambda: sources.state().get("state") == "running")
    app.state.build_review = build_review
    if sources is not None:
        sources.publish_state = publish_state
    limit = getattr(answers, "max_records", None)  # B7: one common limit for history turns and release records
    auth_db = getattr(auth_store, "db_path", None)
    if auth_db is not None:
        try:
            busy_timeout = getattr(auth_store, "_busy_sec", None)
            if busy_timeout is None:
                busy_timeout = _setting_default(config_service, "g9_security", "db_busy_timeout_sec")
            history: HistoryStore = PersistentHistory(Path(auth_db), int(_setting_default(config_service, "web", "chat_history_max_turns")),
                                                      int(_setting_default(config_service, "web", "chat_history_retention_days")),
                                                      float(busy_timeout),
                                                      on_drop=getattr(answers, "forget", None))
        except sqlite3.Error:
            logging.getLogger(__name__).exception("chat_history_store_unavailable")
            history = MemoryHistory(int(limit) if isinstance(limit, int) else None, on_drop=getattr(answers, "forget", None))
    else:
        history = MemoryHistory(int(limit) if isinstance(limit, int) else None, on_drop=getattr(answers, "forget", None))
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

    principal_context: contextvars.ContextVar[str] = contextvars.ContextVar("ui_principal", default="")
    states_context: contextvars.ContextVar[list[dict[str, Any]]] = contextvars.ContextVar("ui_step_states", default=[])
    frame_context: contextvars.ContextVar[bool] = contextvars.ContextVar("ui_frame_required", default=True)
    current_path_context: contextvars.ContextVar[str] = contextvars.ContextVar("ui_current_path", default="")
    csrf_context: contextvars.ContextVar[str] = contextvars.ContextVar("ui_csrf", default="")

    def current_steps(principal: str = "") -> list[dict[str, Any]]:
        context = getattr(app.state, "admin_context", None)  # a first Build sets the knowledge after the app has started
        knowledge = context.knowledge if context is not None else admin
        return step_states(_step_facts(config_service, sources, knowledge, model_service, update_service,
                                       publish_state, publish_readiness, principal))

    def shell(nav: bool = True, current: str = "", role: str = "user") -> dict[str, Any]:
        current = current or current_path_context.get()
        if current.startswith("/admin/model"):
            current = "/admin/model"
        elif current.startswith("/admin/sources"):
            current = "/admin/sources"
        elif current.startswith("/admin/data") or current == "/admin/understood":
            current = "/admin/data"
        elif current.startswith("/admin/update"):
            current = "/admin/update"
        elif current.startswith("/admin/setup/own-number"):
            current = "/admin/setup/check"
        elif current.startswith("/admin/publish"):
            current = "/admin/setup/publish"
        elif current.startswith("/admin/users"):
            current = "/admin/users"
        states = states_context.get() if role == "admin" else []
        if role == "admin" and not states and frame_context.get():
            states = current_steps(principal_context.get())
        result = _shell(config_service, nav, current, role, states)
        result["csrf_token"] = csrf_context.get()
        return result

    def not_published_response(request: Request) -> HTMLResponse:
        role = getattr(request.state, "role", "user")
        provider = getattr(request.state, "step_state_provider", None)
        states = provider() if role == "admin" and callable(provider) else None
        metadata = _shell(config_service, current="/chat", role=role, states=states)
        metadata["csrf_token"] = request.cookies.get("csrf", "")
        body = '<section class="card"><p>{}</p></section>'.format(
            _escape(_text(config_service, "UI-PUBLISH-CLOSED")))
        return response_html(render_app_shell(metadata, body), 503)

    def response_html(body: str, status_code: int = 200) -> HTMLResponse:
        return HTMLResponse(body, status_code=status_code, headers={
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": _REFERRER_POLICY,
            "X-Frame-Options": "DENY", "Cache-Control": "no-store",
        })

    help_path: contextvars.ContextVar[str] = contextvars.ContextVar("help_section", default=help_section(""))

    def user_access(endpoint: Callable[..., Any]) -> Callable[..., Any]:
        endpoint.user_access = True
        return endpoint

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        request.state.role = "user"
        request.state.step_states = []
        principal = ""
        authenticated = False
        matched_route = None
        for route in app.router.routes:
            match, _child_scope = route.matches(request.scope)
            if match is Match.FULL:
                matched_route = route
                break
        endpoint = getattr(matched_route, "endpoint", None)
        changing = getattr(endpoint, "__name__", "") in ("password_change_page", "password_change_submit")
        if request.cookies.get("session"):
            try:
                principal, _token = identity(request, changing=changing)
                admin_check = getattr(auth_store, "is_admin", None)
                request.state.role = "admin" if callable(admin_check) and admin_check(principal) else "user"
                authenticated = True
            except AuthError:
                pass
        request.state.step_state_provider = lambda: current_steps(principal)
        expected_host = str(config_service.safety_floor("network.engine_host")).lower()
        host = request.headers.get("host", "")
        host_name, separator, host_port = host.partition(":")
        port_ok = app.state.bound_port is None or (separator and host_port == str(app.state.bound_port))
        if host_name.lower() not in {expected_host, "localhost"} or not port_ok:
            response: Response = _error_response(config_service, request, "UI-REQUEST-REFUSED", 400)
        elif authenticated and request.state.role == "user" and matched_route is not None \
                and getattr(matched_route, "name", "") != "static" and not getattr(endpoint, "user_access", False):
            response = _error_response(config_service, request, "UI-ADMIN-ONLY", 403)
        elif publish_state is not None and request.state.role != "admin" and request.url.path not in {
                "/", "/login", "/first-run", "/password-change", "/logout"} \
                and not request.url.path.startswith(("/admin", "/static")) and not publish_state.is_open():
            response = not_published_response(request)
        else:
            help_path.set(help_section(request.url.path))
            principal_token = principal_context.set(principal)
            states_token = states_context.set(request.state.step_states)
            frame_token = frame_context.set(request.headers.get("hx-request", "").lower() != "true")
            path_token = current_path_context.set(request.url.path)
            csrf_token = csrf_context.set(request.cookies.get("csrf", ""))
            runner = getattr(answers, "_ai", None)
            polled = request.method == "GET" and request.headers.get("hx-request", "").lower() == "true"
            if runner is not None and not polled and not request.url.path.startswith("/static"):
                runner.used(view=request.method == "GET")  # the background learning gives way
            try:
                response = await call_next(request)
            except Exception as error:
                if getattr(error, "message_id", "") == "MSG-KNW-39":  # the store is busy for a moment: no fault
                    response = _busy_response(config_service, request)
                else:
                    response = _error_response(config_service, request, "UI-ANSWER-FAILED", 500,
                                               reference=_log_fault(error))
            finally:
                principal_context.reset(principal_token)
                states_context.reset(states_token)
                frame_context.reset(frame_token)
                current_path_context.reset(path_token)
                csrf_context.reset(csrf_token)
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
    @user_access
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
            role = getattr(request.state, "role", "user")
            return response_html(render_app_shell(shell(role=role), body), 404)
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
        if request.query_params.get("notice") == "password-changed":
            data["notice"] = _text(config_service, "UI-PASSWORD-CHANGED")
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
                    "error_card": _error_card(config_service, "UI-LOGIN-FAILED")}
            result = response_html(render_login(info, cat, shell(False)), 401)
            csrf_cookie(result, csrf)
            result.set_cookie("csrf_seed", seed, httponly=True, samesite="strict", secure=False, path="/")
            return result
        is_admin = getattr(auth_store, "is_admin", None)
        target = "/password-change" if must_change else "/admin" if callable(is_admin) and is_admin(claims.principal_id) else "/chat"
        result = RedirectResponse(target, status_code=303)
        set_session_response(result, token)
        return result

    @app.get("/password-change")
    @user_access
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
        result = response_html(render_password_change(data, cat, shell(role=request.state.role)))
        csrf_cookie(result, _csrf_value(sessions, _session_binding(sessions, token)))
        set_session(result, token)
        return result

    @app.post("/password-change")
    @user_access
    async def password_change_submit(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        try:
            _principal, token = identity(request, changing=True)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        try:
            if not hmac.compare_digest(data.get("password", "").encode("utf-8"), data.get("confirm", "").encode("utf-8")):
                return _error_response(config_service, request, "UI-PASSWORD-CHANGE-FAILED", 400)
            auth_store.change_password_with_token(token, data.get("current_password", ""), data.get("password", ""))
        except AuthError:
            return _error_response(config_service, request, "UI-PASSWORD-CHANGE-FAILED", 400)
        try:
            identity(request)
        except AuthError:  # the change ended this session: say why the sign-in page comes now
            return RedirectResponse("/login?notice=password-changed", status_code=303)
        return RedirectResponse("/chat", status_code=303)

    @app.post("/logout")
    @user_access
    async def logout(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        if request.cookies.get("session"):
            try:
                leaving, _token = identity(request)
                invalidate_session(request.cookies["session"])
                stop_ai(leaving)  # ai-wire W4: signing out ends this user's AI work
            except AuthError:
                pass
        result = RedirectResponse("/login", status_code=303)
        result.delete_cookie("session", path="/")
        result.delete_cookie("csrf", path="/")
        result.delete_cookie("csrf_seed", path="/")
        return result

    @app.get("/logout")
    @user_access
    async def logout_prompt(request: Request) -> Response:
        try:
            _principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        title = _escape(_text(config_service, "UI-LOGOUT"))
        body = ('<section class="card"><h1>{}</h1><form method="post" action="/logout">'
                '<input type="hidden" name="csrf_token" value="{}"><button type="submit">{}</button></form></section>').format(
                    title, _escape(_csrf_value(sessions, _session_binding(sessions, token))), title)
        result = response_html(render_app_shell(shell(role=request.state.role), body))
        set_session(result, token)
        return result

    def stop_ai(principal_id: str, without_ai: bool = False) -> None:
        cancel = getattr(answers, "cancel_ai", None)
        if callable(cancel):
            with contextlib.suppress(Exception):
                cancel(principal_id, without_ai=without_ai)

    def ai_leads() -> bool:
        status_of = getattr(answers, "ai_status", None)
        try:
            return callable(status_of) and status_of() == ""
        except Exception:
            return False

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

    def closed_conversations(principal_id: str) -> frozenset[str] | None:
        """Conversations that used a column closed since (their questions are not shown); None: not known, so all."""
        check = getattr(answers, "closed_conversations", None)
        if not callable(check):
            return frozenset()
        try:
            return frozenset(check(principal_id))
        except Exception:
            return None

    def chat_body(request: Request, principal_id: str, current: str = "", oob: bool = False) -> str:
        """Every turn is checked again on every display (`can_release`), the turn just answered included."""
        closed = closed_conversations(principal_id)

        def asked_in(ident: str, question: str) -> str:
            if closed is None or ident in closed:
                return _text(config_service, "UI-CLOSED-QUESTION")
            return shown_question(principal_id, question)

        chats = []
        own_chats = history.for_principal(principal_id)
        removed_count = history.take_removed(principal_id) if isinstance(history, PersistentHistory) else 0
        for ident, conv in own_chats:
            if not conv.turns:  # a question that failed leaves no empty entry in the list
                continue
            label = asked_in(ident, conv.title or conv.turns[0].question)
            stamp = _local_time(config_service, conv.created_at or conv.turns[0].created_at) if conv.created_at or conv.turns[0].created_at else ""
            marked = ' aria-current="page"' if ident == current else ""
            chat_actions = ""
            if isinstance(history, PersistentHistory):
                chat_actions = ('<form method="post" action="/chat/rename">{}<input type="hidden" name="conversation_id" value="{}">'
                                '<input name="title" value="{}"><button type="submit">{}</button></form>'
                                '<form method="post" action="/chat/delete" data-confirm="{}">{}'
                                '<input type="hidden" name="conversation_id" value="{}"><button type="submit">{}</button></form>').format(
                    csrf_field(request), _escape(ident), _escape(conv.title or conv.turns[0].question), _escape(_text(config_service, "UI-CHAT-RENAME")),
                    _escape(_text(config_service, "UI-CHAT-DELETE-CONFIRM")), csrf_field(request), _escape(ident), _escape(_text(config_service, "UI-CHAT-DELETE")))
            chats.append('<li><a href="/chat?conversation_id={}"{}>{} <time>{}</time></a>{}</li>'.format(
                _escape(ident), marked, _escape(label), _escape(stamp), chat_actions))
        transcript = []
        conv = history.owned(principal_id, current) if current else None
        is_admin = callable(getattr(auth_store, "is_admin", None)) and bool(auth_store.is_admin(principal_id))
        if conv:
            epoch = getattr(answers, "rights_epoch", None)
            lock_getter = getattr(answers, "coordination_lock", None)

            def render_turns() -> str:
                rendered = []
                said: set[str] = set()
                for turn_index, turn in enumerate(conv.turns, start=1):
                    release_check = getattr(answers, "can_release", None)
                    try:
                        released = callable(release_check) and bool(release_check(principal_id, turn.answer))
                    except Exception:
                        released = False
                    question = asked_in(current, turn.question)
                    if released:
                        shown = turn.answer
                        since_getter = getattr(answers, "since_notes", None)
                        since = since_getter(principal_id, shown) if callable(since_getter) else []
                        if since:  # a quoted file changed since: said under the record, after the release check
                            shown = {**shown, "note_texts": [*shown.get("note_texts", []), *since]}
                        rendered.append(_answer_html(question, shown, config_service, current,
                                                      request.cookies.get("csrf", ""), is_admin, said, turn.ordinal or turn_index,
                                                      turn.created_at, turn.feedback, turn.retry_question,
                                                      isinstance(history, PersistentHistory)))
                    else:  # n12 F6: a "shown once" refusal shows its fixed catalogue text, never "no longer available"
                        fixed_getter = getattr(answers, "fixed_text", None)
                        try:
                            fixed = str(fixed_getter(principal_id, turn.answer) or "") if callable(fixed_getter) else ""
                        except Exception:
                            fixed = ""
                        rendered.append(_refused_turn(question, config_service, fixed))
                return "".join(rendered)

            # one rights state for the whole page; without the two means to prove that, no stored answer is shown
            page = None
            if callable(epoch) and callable(lock_getter):
                try:
                    for _attempt in range(3):
                        lock = lock_getter()
                        if lock is None:
                            break
                        with lock:
                            before = epoch()
                            rendered = render_turns()
                            after = epoch()
                        if before is not None and before == after:
                            page = rendered
                            break
                except Exception as error:
                    _log_fault(error)
            transcript.append(page if page is not None else
                              "".join(_refused_turn(asked_in(current, turn.question), config_service) for turn in conv.turns))
        if oob:
            oob_id = '<input id="conversation-id" type="hidden" name="conversation_id" value="{}" hx-swap-oob="outerHTML">'.format(
                _escape(current))
            oob_history = '<ul id="history-list" hx-swap-oob="innerHTML">{}</ul>'.format("".join(chats))
            return "".join(transcript) + oob_id + oob_history
        def t(key: str) -> str:
            return _escape(_text(config_service, key))

        csrf = csrf_field(request)
        documents_available = False
        pdf_resources = getattr(sources, "pdf_resources", None)
        if callable(pdf_resources):
            try:
                documents_available = bool(pdf_resources())
            except Exception:
                documents_available = False
        document_choice = ('<label class="check"><input type="checkbox" name="search_documents" value="1"><span>{}</span></label>'.format(
            t("UI-PDF-SEARCH-CHOICE")) if documents_available else "")
        question = ('<form class="ask-form" method="post" action="/ask" hx-post="/ask" hx-target="#answer" hx-swap="innerHTML">' + csrf +
                    '<input id="conversation-id" type="hidden" name="conversation_id" value="{}">'.format(_escape(current)) +
                    '<label for="question">{}</label><div class="ask-row">'
                    '<textarea id="question" name="question" rows="2" required aria-describedby="question-hint"></textarea>'
                    '<button type="submit">{}</button></div>{}<p id="question-hint" class="muted">{}</p></form>'.format(
                        t("UI-QUESTION"), t("UI-ASK"), document_choice, t("UI-QUESTION-HINT")))
        script = ('<script src="/static/htmx.min.js" defer></script><script src="/static/htmx-errors.js" defer></script>'
                  '<script src="/static/chat.js" defer></script>' + _COPY_SCRIPT)
        words_link = ('<p><a href="/words">{}</a></p>'.format(t("UI-MEAN-TITLE"))
                      if callable(getattr(answers, "meanings_call", None)) else "")
        # "#answer" must stay truly empty on a new chat: the hint after it is shown by CSS only then
        working = t("UI-WORKING")
        if ai_leads():  # ai-wire W4: at once "the AI is working", the page stays usable, and the calculated answer on request
            working = ('{}<form class="without-ai" method="post" action="/ai/without" hx-post="/ai/without" hx-swap="none">{}'
                       '<button type="submit" class="secondary stop-action">{}</button></form>').format(
                           t("UI-AI-WORKING"), csrf, t("UI-AI-WITHOUT"))
            question = question.replace('<div class="ask-row">', thinking_select() + '<div class="ask-row">', 1)
        composer = ('<div class="composer"><div id="working" class="working" role="status" hidden>{}</div><div id="notice"></div>'
                    '<p id="send-failed" class="send-failed" role="alert" hidden>{}</p>{}</div>'.format(
                        working, t("UI-SEND-FAILED"), question))
        # no database yet: said before any question, with the way to fix it
        notice = ('<section class="card">{}</section>'.format(_no_data_html(config_service, is_admin))
                  if not transcript and not getattr(answers, "connected", True) else "")
        history_list = ('<section class="chat-history"><h2>{}</h2><ul id="history-list">{}</ul>{}</section>'.format(
            t("UI-HISTORY"), "".join(chats), words_link) if chats or words_link else "")
        removed_notice = ('<p class="notice" role="status">{}</p>'.format(_escape(_text(config_service, "UI-CHAT-REMOVED", count=removed_count))) if removed_count else "")
        return ('<link rel="stylesheet" href="/static/chat.css"><div class="chat-layout">' + history_list +
                '<section class="chat-main"><h1 class="sr-only">' + t("UI-CHAT") + '</h1>' + removed_notice + notice + '<div id="answer">' + "".join(transcript) +
                '</div>' + ('' if notice else '<p class="empty-hint">' + t("UI-CHAT-EMPTY") + '</p>') + composer + '</section></div>' + script)

    def thinking_select() -> str:
        """W3: a user's own thinking level, only when the admin allows it (read fresh), never above the highest level."""
        chooser = getattr(answers, "thinking_choice", None)
        try:
            may, level, highest = chooser() if callable(chooser) else (False, "", "")
        except Exception:
            return ""
        if not may:
            return ""
        levels = [name for name in ("fast", "automatic", "deep")]
        allowed = levels[: levels.index(highest) + 1] if highest in levels else [level]
        options = "".join('<option value="{}"{}>{}</option>'.format(
            name, " selected" if name == level else "", _escape(_text(config_service, "UI-AI-THINKING-" + name.upper())))
            for name in allowed)
        return '<label for="thinking">{}</label><select id="thinking" name="thinking">{}</select>'.format(
            _escape(_text(config_service, "UI-AI-THINKING")), options)

    @app.post("/ai/without")
    @user_access
    async def without_ai(request: Request) -> Response:
        """W4 "Answer without AI": stops this user's AI work; the waiting question is answered by the calculated path."""
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        try:
            principal, token = identity(request)
        except AuthError:
            return Response(status_code=204, headers={"HX-Redirect": "/login"})
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        stop_ai(principal, without_ai=True)
        result = Response(status_code=204)
        set_session_response(result, token)
        return result

    @app.get("/chat")
    @user_access
    async def chat_page(request: Request) -> Response:
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        requested = request.query_params.get("conversation_id", "")
        current = requested if history.owned(principal, requested) else ""
        body = await run_in_threadpool(chat_body, request, principal, current)  # may wait for the settings lock
        role = "admin" if callable(getattr(auth_store, "is_admin", None)) and auth_store.is_admin(principal) else "user"
        navigation = shell(current="/chat", role=role)
        result = response_html(render_app_shell(navigation, body))
        set_session(result, token)
        return result

    @app.post("/ask")
    @user_access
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
            conv = history.owned(principal, ident) or Conversation(principal)
        options: dict[str, Any] = {}
        if data.get("thinking"):  # W3: counted only when the admin allows it (checked again in the engine's policy)
            options["thinking"] = data["thinking"]
        if data.get("search_documents") == "1":
            options["search_documents"] = True
        ask_method = getattr(type(answers), "ask", None)
        if callable(ask_method) and "source_change_pending" in inspect.signature(ask_method).parameters:
            options["source_change_pending"] = bool(getattr(sources, "pending_source_change", False))
        try:
            work = asyncio.ensure_future(run_in_threadpool(answers.ask, principal, ident, question, **options))
            poll = float(ai_setting(config_service, "disconnect_check_seconds"))
            while not work.done():  # W4: leaving the page ends this user's AI work
                await asyncio.wait({work}, timeout=poll)
                if not work.done() and await request.is_disconnected():
                    stop_ai(principal)
            raw_answer = work.result()
            answer = _released_answer(raw_answer, config_service)
            answer["worded_text"] = str(_answer_value(raw_answer, "worded_text", "") or "")
            waits = getattr(answers, "wording_waits", None)
            answer["wording_pending"] = bool(callable(waits) and waits(str(answer.get("release_id", "")), principal))
        except AiStopped:
            return Response(status_code=204)  # the user left or signed out: nothing of this question is shown or kept
        except EgressBlockedError:
            return _safety_stop_response(config_service, request)
        except Exception as error:
            return _error_response(config_service, request, "UI-ANSWER-FAILED", 500, reference=_log_fault(error))
        for turn in conv.turns:  # an unfinished text of an earlier question is over
            if isinstance(turn.answer, dict):
                turn.answer["wording_pending"] = False
        last = conv.turns[-1].answer if conv.turns else None  # a pressed button is shown as it read, not as it sends
        offered = last.get("choices", []) if isinstance(last, dict) else []
        question = next((c["label"] for c in offered if c["value"] == question), question)
        if not history.append(principal, ident, Turn(question, answer, datetime.now(timezone.utc).isoformat(),
                                                     retry_question=data.get("question", "").strip())):
            return _error_response(config_service, request, "UI-CONVERSATION-NOT-FOUND", 404)
        is_htmx = _is_htmx(request)
        body = await run_in_threadpool(chat_body, request, principal, ident, is_htmx)  # may wait for the settings lock
        result = response_html(body if is_htmx else render_app_shell(shell(current="/chat", role=request.state.role), body))
        set_session_response(result, token)
        return result

    @app.post("/chat/rename")
    @user_access
    async def rename_chat(request: Request) -> Response:
        data = await _request_form(request, config_service)
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        if not data or not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        rename = getattr(history, "rename", None)
        if callable(rename):
            rename(principal, data.get("conversation_id", ""), data.get("title", ""))
        result = RedirectResponse("/chat", status_code=303)
        set_session_response(result, token)
        return result

    @app.post("/chat/delete")
    @user_access
    async def delete_chat(request: Request) -> Response:
        data = await _request_form(request, config_service)
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        if not data or not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        delete = getattr(history, "delete", None)
        if callable(delete):
            delete(principal, data.get("conversation_id", ""))
        result = RedirectResponse("/chat", status_code=303)
        set_session_response(result, token)
        return result

    @app.post("/feedback")
    @user_access
    async def feedback(request: Request) -> Response:
        data = await _request_form(request, config_service)
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        if not data or not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        vote = data.get("vote", "")
        try:
            ordinal = int(data.get("ordinal", ""))
        except ValueError:
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        conv_id = data.get("conversation_id", "")
        conv = history.owned(principal, conv_id)
        turn = next((item for item in conv.turns if item.ordinal == ordinal), None) if conv else None
        if vote not in {"up", "down"} or turn is None:
            return _error_response(config_service, request, "UI-CONVERSATION-NOT-FOUND", 404)
        release_check = getattr(answers, "can_release", None)
        try:
            if not callable(release_check) or not release_check(principal, turn.answer):
                return _error_response(config_service, request, "UI-ANSWER-NO-LONGER-AVAILABLE", 403)
        except Exception:
            return _error_response(config_service, request, "UI-ANSWER-NO-LONGER-AVAILABLE", 403)
        rate = getattr(history, "rate", None)
        if callable(rate):
            rate(principal, conv_id, ordinal, vote, data.get("note", ""))
        result = RedirectResponse("/chat?conversation_id=" + conv_id, status_code=303)
        set_session_response(result, token)
        return result

    @app.get("/wording")
    @user_access
    async def wording(request: Request) -> Response:
        """The text that follows an answer. Empty for every reason not to show one."""
        try:
            principal, token = identity(request)
        except AuthError:
            return Response(status_code=204, headers={"HX-Redirect": "/login"})
        conv = history.owned(principal, request.query_params.get("conversation_id", ""))
        release_id = request.query_params.get("release_id", "")
        turn = next((t for t in (conv.turns if conv else ()) if isinstance(t.answer, dict)
                     and t.answer.get("release_id") == release_id and t.answer.get("wording_pending")), None)
        writer, check = getattr(answers, "word", None), getattr(answers, "can_release", None)
        text = ""
        if turn is not None and callable(writer) and callable(check):
            try:
                if await run_in_threadpool(check, principal, turn.answer):
                    work = asyncio.ensure_future(run_in_threadpool(writer, principal, release_id))
                    poll = float(ai_setting(config_service, "disconnect_check_seconds"))
                    while not work.done():
                        await asyncio.wait({work}, timeout=poll)
                        if not work.done() and await request.is_disconnected():
                            end = getattr(answers, "end_wording", None)  # the text only, never a running question
                            if callable(end):
                                end(principal)
                    text = work.result()
                    if text and not await run_in_threadpool(check, principal, turn.answer):
                        text = ""
            except EgressBlockedError:
                return _safety_stop_response(config_service, request)
            except Exception as error:
                _log_fault(error)
                text = ""
            turn.answer["wording_pending"] = False
            turn.answer["worded_text"] = text
        result = response_html(_wording_html(config_service, text) if text else "<div></div>")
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
                                         last_reading_time=_local_time(config_service, str(_answer_value(source, "last_reading_time", unknown)))),
            })
        data = {"title": _text(config_service, "UI-STATUS"), "sources": sources,
                "engine_state": str(_answer_value(snapshot, "engine", unknown)),
                "model_state": str(_answer_value(snapshot, "model", unknown))}
        catalog = _catalog(config_service, ("UI-REFRESH-HEALTH", "UI-ENGINE-STATE", "UI-MODEL-STATE"))
        result = response_html(render_status(data, catalog, shell(current="/status", role=request.state.role)))
        set_session_response(result, token)
        return result

    def words_body(request: Request, principal_id: str) -> str:
        def t(key: str, **values: Any) -> str:
            return _escape(_text(config_service, key, **values))

        call = getattr(answers, "meanings_call", None)
        rows = call("saved", principal_id) if callable(call) else None
        parts = []
        for row in rows or ():
            means = "<p>{}</p>".format(_escape(row["means"]).replace("\n", "<br>")) if row["means"] else ""
            parts.append('<li class="card"><p><strong>{}</strong></p>{}<p class="muted">{}</p>'
                         '<form method="post" action="/words/forget">{}<input type="hidden" name="id" value="{}">'
                             '<button type="submit" class="secondary delete-action">{}</button></form></li>'.format(
                             _escape(row["phrase"]), means, t("UI-MEAN-STATE-" + row["state"]), csrf_field(request),
                             int(row["id"]), t("UI-MEAN-FORGET")))
        hidden = int(call("unseen", principal_id) or 0) if callable(call) else 0
        body = "<ul>{}</ul>".format("".join(parts)) if parts else "" if hidden else "<p>{}</p>".format(t("UI-MEAN-NONE"))
        if hidden:  # only the number: nothing of what an entry holds
            body += ('<form class="card" method="post" action="/words/forget">{}<input type="hidden" name="id" value="unseen">'
                     '<button type="submit" class="secondary">{}</button></form>').format(
                         csrf_field(request), t("UI-MEAN-UNSEEN-ONE" if hidden == 1 else "UI-MEAN-UNSEEN", number=hidden))
        return '<h1>{}</h1><p>{}</p>{}<p><a href="/chat">{}</a></p>'.format(
            t("UI-MEAN-TITLE"), t("UI-MEAN-HELP"), body, t("UI-MEAN-BACK"))

    @app.get("/words")
    @user_access
    async def words_page(request: Request) -> Response:
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        body = await run_in_threadpool(words_body, request, principal)
        result = response_html(render_app_shell(shell(current="/words", role=request.state.role), body))
        set_session_response(result, token)
        return result

    @app.post("/words/forget")
    @user_access
    async def words_forget(request: Request) -> Response:
        data = await _request_form(request, config_service)
        if data is None:
            return _error_response(config_service, request, "UI-REQUEST-TOO-LARGE", 413)
        try:
            principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        if not _post_is_same_origin(request, data, sessions):
            return _error_response(config_service, request, "UI-REQUEST-REFUSED", 403)
        call = getattr(answers, "meanings_call", None)
        if callable(call) and data.get("id") == "unseen":
            await run_in_threadpool(call, "forget_unseen", principal)
        elif callable(call) and data.get("id", "").isdigit():
            await run_in_threadpool(call, "forget", principal, int(data["id"]))  # only ever the person's own row
        result = RedirectResponse("/words", status_code=303)
        set_session_response(result, token)
        return result

    @app.get("/help")
    async def help_page(request: Request) -> Response:
        try:
            _principal, token = identity(request)
        except AuthError:
            return RedirectResponse("/login", status_code=303)
        result = response_html(render_app_shell(shell(current="/help", role=request.state.role), render_manual()))
        set_session_response(result, token)
        return result

    from autorag.ui import admin_pages  # late import: admin_pages uses this module's helpers

    def admin_page(body: str, code: int) -> HTMLResponse:
        label = _escape(_text(config_service, "UI-HELP"))
        link = '<p class="help-link"><a href="/help#{}">{}</a></p>'.format(help_path.get(), label)
        return response_html(render_app_shell(shell(current=current_path_context.get(), role="admin"), link + body), code)

    admin_context = admin_pages.AdminContext(
        config_service, auth_store, sessions, identity, admin_page,
        set_session_response, from_this_computer, admin, sources=sources, update=update_service,
        model=model_service, step_state_provider=lambda: current_steps(principal_context.get()),
        publish_state=publish_state)
    app.state.admin_context = admin_context
    app.state.meanings_call = getattr(answers, "meanings_call", None)  # the Confirm page: suggested questions
    admin_pages.register(app, admin_context)

    @app.get("/admin/chat-feedback")
    async def chat_feedback_page(request: Request) -> Response:
        checked = await admin_pages.guard(admin_context, request, post=False)
        if isinstance(checked, Response):
            return checked
        _principal, token, _form = checked
        if not bool(_setting_default(config_service, "web", "chat_feedback_admin_visible")):
            body = '<h1>{}</h1><p>{}</p>'.format(_escape(_text(config_service, "UI-FEEDBACK-TITLE")),
                                                  _escape(_text(config_service, "UI-FEEDBACK-ADMIN-OFF")))
        else:
            rows = history.feedback_rows() if isinstance(history, PersistentHistory) else []
            body = '<h1>{}</h1>'.format(_escape(_text(config_service, "UI-FEEDBACK-TITLE")))
            body += ('<p>{}</p>'.format(_escape(_text(config_service, "UI-FEEDBACK-EMPTY"))) if not rows else
                     '<table><thead><tr><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>'.format(
                         _escape(_text(config_service, "UI-QUESTION")), _escape(_text(config_service, "UI-FEEDBACK-VOTE")),
                         _escape(_text(config_service, "UI-FEEDBACK-NOTE")), "".join(
                             '<tr><td>{}</td><td>{}</td><td>{}</td></tr>'.format(_escape(question), _escape(vote), _escape(note))
                             for question, vote, note, _stamp in rows)))
        response = admin_page(body, 200)
        admin_context.keep_session(response, token)
        return response

    if publish_state is not None:
        from autorag.engine.flow_checks import FlowChecks

        checks = FlowChecks(config_service, answers, lambda: app.state.admin_context.knowledge, publish_state, model_service)
        app.state.flow_checks = checks

        async def checked_admin(request: Request) -> tuple[str, str, dict[str, str]] | Response:
            return await admin_pages.guard(admin_context, request, post=True)

        @app.post("/admin/publish/check")
        async def publish_check(request: Request) -> Response:
            checked = await checked_admin(request)
            if isinstance(checked, Response):
                return checked
            principal, token, _data = checked
            result = await run_in_threadpool(checks.benchmark, principal)
            response = JSONResponse(result)
            admin_context.keep_session(response, token)
            return response

        @app.get("/admin/publish/state")
        async def publish_status(request: Request) -> Response:
            checked = await admin_pages.guard(admin_context, request, post=False)
            if isinstance(checked, Response):
                return checked
            _principal, token, _data = checked
            response = JSONResponse(publish_state.snapshot())
            admin_context.keep_session(response, token)
            return response

        @app.post("/admin/publish/own-number")
        async def publish_own_number(request: Request) -> Response:
            checked = await checked_admin(request)
            if isinstance(checked, Response):
                return checked
            principal, token, data = checked
            try:
                expected: str | None = data.get("known_number") or None
                result = await run_in_threadpool(checks.own_number, principal, data.get("question", ""), expected,
                                                 data.get("unit", ""))
            except Exception as error:
                logging.getLogger(__name__).error("publish_own_number_failed error_type=%s", type(error).__name__)
                reason = str(getattr(error, "message_id", type(error).__name__))
                result = {"status": "not_checked", "message_id": "UI-FLOW-CALC-NOT-CHECKED",
                          "reason": reason,
                          "message": _text(config_service, "UI-FLOW-OWN-NUMBER-ERROR",
                                            reason=_text(config_service, reason) if reason.startswith("UI-") else reason)}
            response = JSONResponse(result)
            admin_context.keep_session(response, token)
            return response


    if publish_state is not None and publish_readiness is not None:
        @app.post("/admin/publish")
        async def publish_now(request: Request) -> Response:
            checked = await admin_pages.guard(admin_context, request, post=True)
            if isinstance(checked, Response):
                return checked
            _principal, token, _data = checked
            try:
                facts = await run_in_threadpool(publish_readiness)
                opened = await run_in_threadpool(publish_state.publish, facts)
            except Exception as error:
                return admin_pages.refused(admin_context, request, token, "UI-PUBLISH-CHECK-FAILED", 503)
            if not opened:
                state = publish_state.snapshot()
                if state.get("published"):
                    response = JSONResponse({"published": True,
                                             "message": _text(config_service, "UI-PUBLISH-OPEN-WRITE-FAILED")})
                    admin_context.keep_session(response, token)
                    return response
                reason = str(state.get("reason") or "UI-PUBLISH-STATE-WRITE-FAILED")
                return admin_pages.refused(admin_context, request, token, reason, 409)
            state = publish_state.snapshot()
            if state.get("reason"):
                reason = _text(config_service, str(state["reason"]))
                response = JSONResponse({"published": True,
                                         "message": _text(config_service, "UI-PUBLISH-ALREADY-OPEN-RECHECK", step=reason)})
                admin_context.keep_session(response, token)
                return response
            return admin_pages.done(admin_context, token, "/admin/users")

    if model_service is not None and getattr(answers, "_ai", None) is not None:
        # run-layer L3: meanings and everyday names in the background; the layer page uses app.state.layer_learner
        app.state.layer_learner = layer_learn.Learner(lambda: admin_context.knowledge, answers._ai, config_service)  # noqa: SLF001
        if update_service is not None:  # person9: a ready model looks once at the columns the rules left open
            learner = app.state.layer_learner
            learner.collect = lambda: app_update.collect_columns(update_service, config_service)
        app.state.layer_learner.start()
    from autorag.ui import model_pages
    model_pages.register(app, admin_context)
    from autorag.ui import understood_pages
    understood_pages.register(app, admin_context)
    from autorag.ui import build_review_pages
    build_review_pages.register(app, admin_context)
    return app


_COPY_SCRIPT = '<script src="/static/copy-details.js" defer></script>'


def _escape(value: Any) -> str:
    from html import escape
    return escape(str(value), quote=True)


_FAULT_FRAMES = 8  # places named in the log line of a fault


def _log_fault(error: BaseException) -> str:
    """A reference number for the user and the log (kind and place only, never the question or a value)."""
    reference = secrets.token_hex(8)
    frames = traceback.extract_tb(error.__traceback__) if error.__traceback__ else []
    own = [frame for frame in frames if "autorag" in frame.filename] or list(frames)
    place = " < ".join("{}:{}:{}".format(Path(frame.filename).name, frame.name, frame.lineno)
                       for frame in reversed(own[-_FAULT_FRAMES:])) or "unknown"
    logging.getLogger(__name__).error("Answer request failed ref=%s type=%s at=%s", reference, type(error).__name__, place)
    return reference


def _error_card(config: Any, message_key: str, *, script: bool = True, server_fault: bool = False, **values: Any) -> str:
    """`script=False` for a card swapped into the chat page, which already loads copy-details.js (no second click handler)."""
    message = _text(config, message_key, **values)
    cause = "-SERVER" if server_fault else "-GENERIC"  # a fault of the app is never blamed on sign-in or rights
    return ('<section class="error-card" role="alert"><h1>{}</h1><p>{}</p>'
            '<h2>{}</h2><p>{}</p><h2>{}</h2><p>{}</p>'
            '<button type="button" data-copy-details="{}" data-copied="{}">{}</button>'
            '<span aria-live="polite"></span></section>' + (_COPY_SCRIPT if script else '')).format(
                _escape(_text(config, "UI-ERROR-TITLE")), _escape(message),
                _escape(_text(config, "UI-ERROR-WHY")), _escape(_text(config, "UI-ERROR-WHY" + cause)),
                _escape(_text(config, "UI-ERROR-NEXT")), _escape(_text(config, "UI-ERROR-NEXT" + cause)),
                _escape(message), _escape(_text(config, "UI-COPIED")), _escape(_text(config, "UI-COPY-DETAILS")))


def _refused_turn(question: str, config: Any, fixed: str = "") -> str:
    return '<article><div class="turn-question"><p>{}</p></div><div class="turn-answer card"><p>{}</p></div></article>'.format(
        _escape(question), _escape(fixed or _text(config, "UI-ANSWER-NO-LONGER-AVAILABLE")))


def _safety_stop_response(config: Any, request: Request) -> HTMLResponse:
    card = '<section class="safety-stop card" role="alert"><p>{}</p></section>'.format(
        _escape(_text(config, "UI-SAFETY-STOPPED")))
    if _is_htmx(request):
        return HTMLResponse(card, status_code=503)
    role = getattr(request.state, "role", "user")
    provider = getattr(request.state, "step_state_provider", None)
    states = provider() if role == "admin" and callable(provider) else None
    return HTMLResponse(render_app_shell(_shell(config, current="/chat", role=role, states=states), card), status_code=503)


def _busy_response(config: Any, request: Request) -> HTMLResponse:
    """The sentence alone, without an error card; a page that was only read can be opened again."""
    card = '<section class="card" role="status"><p>{}</p></section>'.format(_escape(_text(config, "MSG-KNW-39")))
    if _is_htmx(request):
        return HTMLResponse(card, status_code=503)
    if request.method == "GET":
        card = card.replace("</section>", '<p><a class="button-link" href="{}">{}</a></p></section>'.format(
            _escape(request.url.path), _escape(_text(config, "UI-TRY-AGAIN"))))
    role = getattr(request.state, "role", "user")
    return HTMLResponse(render_app_shell(_shell(config, role=role), card), status_code=503)


def _is_htmx(request: Request | None) -> bool:
    return request is not None and request.headers.get("hx-request", "").lower() == "true"


def _error_response(config: Any, request: Request | None, message_key: str, status_code: int, **values: Any) -> HTMLResponse:
    """WO-APP5 point 5: an htmx request gets the card alone (static/htmx-errors.js lets htmx swap a 4xx/5xx into #answer); any other
    request (no JavaScript) gets a full page with the card. Text is escaped in `_error_card` either way."""
    fault = status_code >= 500
    if _is_htmx(request):
        return HTMLResponse(_error_card(config, message_key, script=False, server_fault=fault, **values), status_code=status_code)
    current = "/chat" if request is not None and request.url.path == "/ask" else ""
    role = getattr(request.state, "role", "user") if request is not None else "user"
    provider = getattr(request.state, "step_state_provider", None) if request is not None else None
    states = provider() if role == "admin" and callable(provider) else None
    page = render_app_shell(_shell(config, current=current, role=role, states=states),
                            _error_card(config, message_key, server_fault=fault, **values))
    return HTMLResponse(page, status_code=status_code)


def step_states(facts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    order = ("ai", "data", "build", "check", "updates", "publish")
    states: list[dict[str, Any]] = []
    for number, key in enumerate(order, 1):
        fact = facts.get(key, {}); waiting = next((s for s in states if s["state"] != "done"), None)
        locked = waiting is not None and fact.get("free") is not True  # "free": usable although an earlier step is open
        state = "locked" if locked else fact.get("state") if fact.get("state") in ("working", "problem") else "done" if fact.get("done") is True else "open"
        reason = waiting["reason"] if locked else "UI-SETUP-READY" if state == "done" else fact.get("reason", "UI-SETUP-NOT-READY")
        states.append({"number": number, "step": key, "state": state, "reason": str(reason)})
    return states


def _new_build(config: Any) -> bool:
    try:
        return bool(config.engine_setting("build_route", "new_build"))
    except (KeyError, ConfigError):
        return False


def _shell(config: Any, nav: bool = True, current: str = "", role: str = "user",
           states: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    title = _text(config, "UI-APP-TITLE")
    links: list[dict[str, Any]] = []
    if nav and role == "admin":
        step_links = (("UI-SETUP-MODEL", "/admin/model"), ("UI-SETUP-DATA", "/admin/sources"), ("UI-SETUP-BUILD", "/admin/data"),
                      ("w2.screen.step_check", "/admin/setup/check"), ("UI-SETUP-UPDATE", "/admin/update"),
                      ("w2.screen.step_publish", "/admin/setup/publish"))
        state_labels = {"open": "w2.screen.state.open", "locked": "w2.screen.state.locked",
                        "working": "w2.screen.state.working", "done": "w2.screen.state.done", "problem": "w2.screen.state.problem"}
        links = [{"href": href, "label": _text(config, "w2.screen.menu_item", number=s["number"], step=_text(config, key), state=_text(config, state_labels[s["state"]])),
                  "number": s["number"], "step": _text(config, key), "state_label": _text(config, state_labels[s["state"]]),
                  "state": s["state"], "title": _text(config, "w2.screen.menu_tooltip", step=_text(config, key), reason=_text(config, s["reason"])), "current": bool(href and current == href)}
                 for (key, href), s in zip(step_links, states or step_states({}))]
        links.append({"href": "/admin/users", "label": _text(config, "UI-ADMIN-USERS"),
                      "title": _text(config, "UI-ADMIN-USERS"), "current": current == "/admin/users"})
        links.append({"href": "/admin/chat-feedback", "label": _text(config, "w2.screen.chat_feedback"),
                      "title": _text(config, "w2.screen.chat_feedback"), "current": current == "/admin/chat-feedback"})
        if _new_build(config):
            links.append({"href": "/admin/build-review", "label": _text(config, "BUILD-REVIEW-MENU"),
                          "title": _text(config, "BUILD-REVIEW-MENU"), "current": current.startswith("/admin/build-review")})
        links.insert(0, {"href": "/admin", "label": _text(config, "w2.screen.home"),
                         "title": _text(config, "w2.screen.home"), "icon": "home", "current": current == "/admin"})
        links.extend(({"href": "/chat", "label": _text(config, "w2.screen.new_chat"), "title": _text(config, "w2.screen.new_chat"), "icon": "new-chat", "current": current == "/chat"},
                      {"href": "/words", "label": _text(config, "UI-MEAN-TITLE"), "title": _text(config, "UI-MEAN-TITLE"), "current": current == "/words"},
                      {"href": "/status", "label": _text(config, "UI-STATUS"), "title": _text(config, "UI-STATUS"), "current": current == "/status"},
                      {"href": "/admin/model", "label": _text(config, "w2.screen.settings"), "title": _text(config, "w2.screen.settings"), "icon": "settings", "current": False},
                      {"href": "/help", "label": _text(config, "UI-HELP"), "title": _text(config, "UI-HELP"), "icon": "help", "current": current == "/help"},
                      {"href": "/logout", "label": _text(config, "UI-LOGOUT"), "title": _text(config, "UI-LOGOUT"), "icon": "logout", "current": False}))
    elif nav:
        links.extend(({"href": "/chat", "label": _text(config, "w2.screen.new_chat"), "title": _text(config, "w2.screen.new_chat"), "icon": "new-chat", "current": current == "/chat"},
                      {"href": "/chat#history-list", "label": _text(config, "w2.screen.my_chats"), "title": _text(config, "w2.screen.my_chats"), "icon": "chats", "current": False},
                      {"href": "/words", "label": _text(config, "UI-MEAN-TITLE"), "title": _text(config, "UI-MEAN-TITLE"), "current": current == "/words"},
                      {"href": "/status", "label": _text(config, "UI-STATUS"), "title": _text(config, "UI-STATUS"), "current": current == "/status"},
                      {"href": "/password-change", "label": _text(config, "UI-PASSWORD-CHANGE"), "title": _text(config, "UI-PASSWORD-CHANGE"), "icon": "password", "current": current == "/password-change"},
                      {"href": "/logout", "label": _text(config, "UI-LOGOUT"), "title": _text(config, "UI-LOGOUT"), "icon": "logout", "current": False}))
    return {"app_title": title, "menu_toggle": _text(config, "w2.screen.hide_menu"), "navigation": links}


# One result line as the engine words it: "<measure name>: <number>". Only the look changes; label and number stay as written.
_VALUE_LINE = re.compile(r"(.{1,120}?): (-?\d[\d,]*(?:\.\d+)?%?)")


def _text_html(text: str, amounts: Any = (), measure: str = "") -> str:
    """One value: large number. Several values: a table with aligned numbers. Anything else: the text as it is.
    `measure`: the name of the one figure an answer is about; several lines that are not named like it are its breakdown: the name
    is the table's heading and every number gets thousands separators."""
    found = [_VALUE_LINE.fullmatch(line) for line in text.split("\n")]

    breakdown = bool(measure) and len(found) > 1 and all(found) and measure not in {m[1] for m in found}

    def shown(match: Any) -> str:  # only an amount, or a figure's breakdown, gets thousands separators
        return grouped_thousands(match[2]) if breakdown or match[1] in amounts else match[2]

    if not all(found):
        return '<p class="answer-text">{}</p>'.format(_escape(text))
    if len(found) == 1:
        return ('<p class="answer-text answer-number"><span class="number-label">{}<span class="sr-only">: </span></span>'
                '<span class="number-value">{}</span></p>').format(_escape(found[0][1]), _escape(shown(found[0])))
    rows = "".join('<tr><th scope="row">{}</th><td>{}</td></tr>'.format(_escape(m[1]), _escape(shown(m))) for m in found)
    head = '<thead><tr><th></th><th scope="col">{}</th></tr></thead>'.format(_escape(measure)) if breakdown else ""
    return '<div class="table-scroll" tabindex="0"><table class="answer-table">{}<tbody>{}</tbody></table></div>'.format(head, rows)


def _one_measure(source: Any) -> str:
    """The name of the figure when an answer is about exactly one, else ""."""
    names = {str(item.get("measure", "")) for item in source if isinstance(item, dict)}
    return names.pop() if len(names) == 1 else ""


def _unique(values: Any) -> str:
    return ", ".join(dict.fromkeys(str(value) for value in values if str(value)))


# the replies that only mean "there is no database": the page says it in its own words (the catalogue text of the first one
# names command-line options)
_NO_DATA_IDS = frozenset({"MSG-REP-CLI-need-source", "UI-SOURCE-NOT-CONNECTED"})
_PROTECTED_IDS = frozenset({"PLAN-SAY-PROTECTED", "CAT-REFUSE-PROTECTED"})


def _no_data_html(config: Any, is_admin: bool) -> str:
    """"No data connected yet", with the link to the sources page for an administrator, else whom to ask."""
    action = ('<a href="/admin/sources">{}</a>'.format(_escape(_text(config, "UI-NO-DATA-CONNECT"))) if is_admin
              else _escape(_text(config, "UI-NO-DATA-ASK")))
    return '<p class="answer-text">{}</p><p>{}</p>'.format(_escape(_text(config, "UI-NO-DATA")), action)


def _wording_html(config: Any, text: str) -> str:
    return '<section class="ai-result-wording"><p class="muted">{}</p><p>{}</p></section>'.format(
        _escape(_text(config, "UI-WORDED-RESULT-LABEL")), _escape(text))


def _wording_waiting_html(answer: Any, conversation_id: str) -> str:
    """An empty block that fetches the text once it is ready; no text leaves it empty (nothing is missing)."""
    release_id = str(_answer_value(answer, "release_id", "") or "")
    if not _answer_value(answer, "wording_pending", False) or not conversation_id or not release_id:
        return ""
    return ('<div class="ai-result-wording" hx-get="/wording?conversation_id={}&amp;release_id={}" hx-trigger="load" '
            'hx-swap="outerHTML"></div>').format(_escape(conversation_id), _escape(release_id))


def _answer_html(question: str, answer: Any, config: Any, conversation_id: str = "", csrf: str = "",
                 is_admin: bool = False, said: set[str] | None = None, ordinal: int = 0,
                 created_at: str = "", feedback: str = "", retry_question: str = "",
                 feedback_enabled: bool = False) -> str:
    """One turn: the question, then exactly one of: a question back (choices), "not answered" (refusal), or an answer.
    Empty fields are left out."""
    def t(key: str) -> str:
        return _escape(_text(config, key))

    source = _answer_value(answer, "sources", _answer_value(answer, "source_lines", [])) or []
    text = str(_answer_value(answer, "text", _answer_value(answer, "answer", "")))
    worded_text = str(_answer_value(answer, "worded_text", "") or "")
    choices = _answer_value(answer, "choices", []) or []
    message_id = str(_answer_value(answer, "message_id", "") or "")
    note_texts = tuple(dict.fromkeys(str(item) for item in (_answer_value(answer, "note_texts", ()) or ()) if str(item)))
    # "not confirmed complete" is said once per conversation; the admin gets the place to confirm it
    incomplete = _text(config, "MSG-SEM-22")
    if said is not None and incomplete in note_texts:
        if incomplete in said:
            note_texts = tuple(item for item in note_texts if item != incomplete)
        said.add(incomplete)
    link = ' <a href="/admin/data#complete">{}</a>'.format(t("UI-COMPLETE-LINK")) if is_admin else ""
    notes_html = ('<section class="answer-notes"><h3>{}</h3><ul>{}</ul></section>').format(
                      t("UI-PLEASE-NOTE" if message_id and not source else "UI-ANSWER-NOTES"),
                      "".join("<li>{}{}</li>".format(_escape(item), link if item == incomplete else "")
                              for item in note_texts)) if note_texts else ""
    id_html = ('<details class="for-it"><summary>{}</summary><p class="message-id"><code>{}</code></p></details>'.format(
        t("UI-DETAILS-IT"), _escape(message_id)) if message_id else "")
    buttons = ""
    if choices:
        buttons = "".join(('<form method="post" action="/ask" hx-post="/ask" hx-target="#answer" hx-swap="innerHTML">'
                           '<input type="hidden" name="csrf_token" value="{}">'
                           '<input type="hidden" name="conversation_id" value="{}">'
                           '<button type="submit" class="secondary" name="question" value="{}">{}</button></form>').format(
                               _escape(csrf), _escape(conversation_id), _escape(_choice(item)["value"]),
                               _escape(_choice(item)["label"])) for item in choices)
    if choices and (message_id or not source):  # a question back; with a number the buttons stand under it
        body = '<h2 class="card-title">{}</h2><p class="answer-text">{}</p><div class="choices">{}</div>{}{}'.format(
            t("UI-QUESTION-BACK"), _escape(text), buttons, notes_html, id_html)
        kind = "ask-back"
    elif message_id == "W2-CHAT-TALK" and not source:  # a friendly reply is no refusal
        body = '<h2 class="sr-only">{}</h2><p class="answer-text">{}</p>{}'.format(t("UI-ANSWER"), _escape(text), notes_html)
        kind = "result"
    elif message_id and not source:
        said = (_no_data_html(config, is_admin) if message_id in _NO_DATA_IDS
                else '<p class="answer-text">{}</p>'.format(_escape(text)))
        if is_admin and message_id in _PROTECTED_IDS:  # the admin reads where it is opened; nobody else is told
            said += '<p><a href="/admin/understood">{}</a></p>'.format(t("UI-ADMIN-NAMES-WHERE"))
        elif is_admin and message_id == "PLAN-SAY-NOT-CONFIRMED":
            said += '<p><a href="/admin/understood">{}</a></p>'.format(t("UI-ADMIN-CONFIRM-WHERE"))
        body = '<h2 class="card-title">{}</h2>{}{}{}'.format(t("UI-NOT-ANSWERED"), said, notes_html, id_html)
        kind = "refusal"
    else:
        read_note = str(_answer_value(answer, "read_note", "") or "")
        body = '<h2 class="sr-only">{}</h2>{}{}{}{}{}{}{}{}'.format(
            t("UI-ANSWER"), '<p class="notice read-note">{}</p>'.format(_escape(read_note)) if read_note else "", _text_html(text, _answer_value(answer, "amounts", ()) or (), _one_measure(source)), _day_html(answer), notes_html,
            '<div class="choices">{}</div>'.format(buttons) if buttons else "", id_html, _evidence_html(answer, source, config),
            _wording_html(config, worded_text) if worded_text else _wording_waiting_html(answer, conversation_id),
            _thoughts_html(answer, config))
        kind = "result"
    retry = ('<form method="post" action="/ask"><input type="hidden" name="csrf_token" value="{}">'
             '<input type="hidden" name="conversation_id" value="{}"><input type="hidden" name="question" value="{}">'
             '<button class="secondary" type="submit">{}</button></form>').format(
                 _escape(csrf), _escape(conversation_id), _escape(retry_question or question), t("UI-TRY-AGAIN")) if conversation_id else ""
    feedback_form = ('<form class="answer-feedback" method="post" action="/feedback">'
                     '<input type="hidden" name="csrf_token" value="{}"><input type="hidden" name="conversation_id" value="{}">'
                     '<input type="hidden" name="ordinal" value="{}"><button name="vote" value="up" aria-label="{}">+</button>'
                     '<button name="vote" value="down" aria-label="{}">−</button><label>{}<input name="note" value="{}"></label>'
                     '<button type="submit">{}</button><span>{}</span></form>').format(
        _escape(csrf), _escape(conversation_id), ordinal, t("UI-FEEDBACK-UP"), t("UI-FEEDBACK-DOWN"),
        t("UI-FEEDBACK-NOTE"), _escape(feedback), t("UI-FEEDBACK-SAVE"),
        t("UI-FEEDBACK-ADMIN-ON" if _setting_default(config, "web", "chat_feedback_admin_visible") else "UI-FEEDBACK-ADMIN-OFF")) if conversation_id and feedback_enabled else ""
    shown_date = '<time class="answer-date">{}</time>'.format(_escape(_local_time(config, created_at))) if created_at else ""
    actions = ('<div class="answer-actions">{}{}<button type="button" class="answer-icon" data-copy-answer="{}" '
               'data-copied="{}" data-copy-failed="{}" title="{}" aria-label="{}">'
               '<span aria-hidden="true">⧉</span></button><span class="answer-action-status" role="status"></span>{}</div>').format(
                   shown_date, retry, _escape(text), t("UI-COPIED"), t("UI-COPY-FAILED"), t("UI-ANSWER-COPY"), t("UI-ANSWER-COPY"), feedback_form)
    return ('<article><div class="turn-question"><p>{}</p></div><div class="turn-answer card {}">{}{}</div></article>'.format(
        _escape(question), kind, body, actions))


def _thoughts_html(answer: Any, config: Any) -> str:
    """ai-wire W3: the AI's steps and its raw thoughts in a CLOSED fold-out marked "not checked"; when the hidden-name check took
    the thoughts out, one sentence instead."""
    steps = int(_answer_value(answer, "ai_steps", 0) or 0)
    thoughts = str(_answer_value(answer, "thoughts", "") or "")
    note = str(_answer_value(answer, "thoughts_note", "") or "")
    parts = []
    if steps:
        parts.append('<p class="muted ai-steps">{}</p>'.format(_escape(_text(config, "UI-AI-STEPS", steps=steps))))
    if thoughts:
        parts.append('<details class="ai-thoughts"><summary>{}</summary><pre>{}</pre></details>'.format(
            _escape(_text(config, THOUGHTS_NOT_CHECKED)), _escape(thoughts)))
    elif note:
        parts.append('<p class="muted ai-thoughts-left-out">{}</p>'.format(_escape(note)))
    return "".join(parts)


def _answered_with(answer: Any, config: Any) -> str:
    if not int(_answer_value(answer, "ai_steps", 0) or 0):
        return _text(config, "UI-ANSWERED-WITHOUT-AI")
    name = str(_answer_value(answer, "ai_model", "") or "")
    return _text(config, "UI-ANSWERED-WITH-AI", model=name or _text(config, "UI-ADMIN-MODEL-COMPANY"))


def _day_html(answer: Any) -> str:
    """The warning that a number is not today's figure: one sentence right at the number and again in "how I got this"."""
    sentence = str(_answer_value(answer, "day_notice", "") or "")
    return '<p class="notice day-notice">{}</p>'.format(_escape(sentence)) if sentence else ""


def _evidence_html(answer: Any, source: Any, config: Any) -> str:
    """The small source card and the folded "how I got this"."""
    def t(key: str) -> str:
        return _escape(_text(config, key))

    lines = [item for item in source if isinstance(item, dict)]
    other = [str(item) for item in source if not isinstance(item, dict) and str(item)]
    # the engine's own source period first: it names the last day that is inside the period
    period = _unique(item.get("period", "") for item in lines) or str(_answer_value(answer, "period", "") or "")
    read = str(_answer_value(answer, "reading_time", "") or "")
    facts = (("UI-PERIOD", _readable_days(config, period)),
             ("UI-SOURCES", _unique(item.get("source", "") for item in lines) or _unique(other)),
             ("UI-READING-TIME", _local_time(config, read)))
    pairs = "".join('<div><dt>{}</dt><dd>{}</dd></div>'.format(t(key), _escape(value)) for key, value in facts if value)
    card = '<dl class="source-card">{}</dl>'.format(pairs) if pairs else ""
    steps = _readable_days(config, str(_answer_value(answer, "steps", _answer_value(answer, "why", "")) or ""))
    if steps and _answer_value(answer, "row_limited", False):
        card += '<p class="notice">{}</p>'.format(_escape(steps))  # the limit on the user's rows is never folded away
    details = "".join("<li>{}</li>".format(_escape(_text(config, "UI-SOURCE-LINE",
        measure=item.get("measure", ""), source=item.get("source", ""), tables=", ".join(item.get("tables", [])),
        period=_readable_days(config, str(item.get("period", ""))), filters=item.get("filters", ""), read_at=_local_time(config, str(item.get("read_at", "")))))) for item in lines)
    notes = "".join("<li>{}</li>".format(_escape(str(note))) for note in _answer_value(answer, "note_texts", ()) or ())
    inner = ("<ul>{}</ul>".format(details) if details else "") + ("<p>{}</p>".format(_escape(steps)) if steps else "")
    if inner and notes:  # "I read ... as ..." belongs to how the number was got (askback3)
        inner += "<ul>{}</ul>".format(notes)
    exact = "".join("<li>{}</li>".format(_escape(str(item))) for item in _answer_value(answer, "exact_values", ()) or ())
    if exact:  # the figures above are rounded; here they are as the database returned them
        inner += "<p>{}</p><ul>{}</ul>".format(t("UI-EXACT-VALUES"), exact)
    inner = _day_html(answer) + inner if inner else inner
    inner += "<p>{}</p>".format(_escape(_answered_with(answer, config)))  # every answer says which path answered
    if inner:
        card += '<details><summary>{}</summary>{}</details>'.format(t("UI-WHY"), inner)
    return card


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
