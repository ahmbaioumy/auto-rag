"""The app in one process (WO-APP3 point H). Start order: egress guard -> settings -> audit -> stores -> knowledge -> gate -> engine ->
web server on 127.0.0.1; stop in the reverse order.

The web server is made by a factory that is passed in (`ServerFactory`), so this file needs no web framework and is testable
without one. The server gets `AppParts`; its chat route calls `parts.answers.ask(principal_id, conversation_id, question)`.
A first start without any user issues the one-time first-admin token (owner-only file, `BootstrapManager`) and tells the server to
show the existing first-run page; the token, any password and the session key are never logged, printed or put on a command line
(the session key lives in the OS vault).
"""

from __future__ import annotations

import functools
import collections
import contextlib
import dataclasses
import hashlib
import inspect
import json
import logging
import os
import re
import secrets
import threading
from collections.abc import Iterator, Callable, Mapping, Sequence
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import yaml

from autorag.engine import value_store
from autorag.engine import answer_engine as ae
from autorag.engine import answer_router as ar
from autorag.engine.config import SETTINGS_LOCK
from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import app_sources as src
from autorag.engine import discovery
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_build as kb
from autorag.engine import build_run
from autorag.engine import layer_publish
from autorag.engine import live_switch
from autorag.engine import refresh_wire
from autorag.engine import catalogue as cg
from autorag.engine import wording
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine import metric_guards as mg
from autorag.engine import pack_validator
from autorag.engine import plan_way
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine import source_review as src_review
from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine import private_codes
from autorag.engine.auth_store import AuthStore, BootstrapManager, KeyringVault
from autorag.engine.config import ConfigService, EngineConfig, get_message
from autorag.engine.app_update import create_update_service
from autorag.engine import column_model
from autorag.engine.app_model import AppModelService
from autorag.engine import ai_reasons
from autorag.engine import ai_path
from autorag.engine import result_wording as rw
from autorag.engine.ai_path import AiRunner
from autorag.engine.egress_guard import EgressGuard, WatchdogFailureError
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings
from autorag.engine.path_allow import PathRejectedError, check_lexical_path, validate_path
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector

_LOG = logging.getLogger("autorag.app")
_SEC = "g9_security"
_APP = "app_main"
STEPS = ("egress", "settings", "audit", "stores", "knowledge", "gate", "engine", "server")


class Server(Protocol):
    def serve(self) -> None: ...  # blocks until the server is told to stop

    def shutdown(self) -> None: ...


@dataclasses.dataclass
class AppParts:
    config: EngineConfig
    config_service: ConfigService
    egress: EgressGuard
    audit: AuditStore
    auth: AuthStore
    store: KnowledgeStore
    answers: Answers
    bootstrap: BootstrapManager
    first_run: bool
    host: str
    port: int
    source: kb.KnowledgeSource | None = None
    admin: AdminKnowledge | None = None  # the admin pages' view of the knowledge layer (None: no source configured)
    pack: Mapping[str, Any] | None = None
    gate: Any = None
    entrypoint: Any = None
    data_root: Path | None = None
    update_service: Any = None
    model_service: Any = None


ServerFactory = Callable[[AppParts], Server]


@dataclasses.dataclass(frozen=True)
class _Release:
    """What one shown answer was released under (kept per user and release id, never per answer text)."""

    texts: tuple[str, ...]
    resources: tuple[str, ...]
    handoff: Any  # the engine's handoff of a released answer; None for a refusal
    state: tuple[Any, Any]  # (mask setting, hide-list key) read before the answer was made
    columns: str | None  # the classification key of the columns used, in the answer's generation
    once: bool = False  # B1: a reply that names something but carries no dependencies: shown once, then no longer available
    notes: tuple[str, ...] = ()  # the finished note sentences of this answer; no other note is shown under it
    choices: tuple[str, ...] = ()  # OWN-28: the questions of its buttons; no other button is shown under it
    access: Any = None  # the user's roles and rights version before the answer: moved = `reach` is compared
    kept: Any = frozenset()  # the columns kept hidden before the answer was made: it can not have read or named those
    quoted: tuple[tuple[str, tuple[Any, ...]], ...] = ()  # the PDF files quoted, with the reading they were quoted from
    rows: Any = ()  # (table or column used, this person's row rule for it) as the answer was made
    reach: Any = None  # (paths allowed, paths denied) to this person before the answer was made


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


class _Unknown:
    """A value that could not be read: equal to nothing, so a record holding it is never shown (fail closed)."""

    def __eq__(self, other: object) -> bool:
        return False

    __hash__ = object.__hash__


class _AnswerPairChanged(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class _PdfAnswer(ae.Answer):
    """An answer of quoted passages, with the readings they come from (for the history's "changed since")."""

    quoted: tuple[tuple[str, tuple[Any, ...]], ...] = ()


class Answers:
    """The calls the web server makes. `conversation_id` is kept for the chat page; follow-up memory is a later step.

    Every answer handed to the page gets a release id; its release record keeps the identity it was released under (role scope,
    ACL version, generation and watermarks, mask setting, hide-list key, approved sources, resources, the classification of the
    columns used). `can_release` compares that record with the identity in force now before EVERY display, the first one directly
    after the answer included: changed rights, mask setting, hide list or classification of the columns used = not shown
    (UI-ANSWER-NO-LONGER-AVAILABLE); only the generation or the watermarks moved (a refresh) with everything else unchanged = shown,
    with the reading time the answer carries. A record vouches only for its own text and its own user.
    PM ruling (finding 1): there is no global lock between this comparison and the page leaving the server; a change saved in that
    moment applies from the next display on. That remaining moment is accepted."""

    @property
    def connected(self) -> bool:
        """At least one numeric or document source can answer questions."""
        return self._engine is not None or self._pdf_index_ready()

    @property
    def max_records(self) -> int:
        """B7: the one limit for release records AND history turns (app_main.release_records_max)."""
        return max(self._max, 1)

    def on_drop(self, listener: Callable[[str, str], None]) -> None:
        """B7: `listener(principal_id, release_id)` is called (outside the lock) for every record dropped by the limit."""
        self._dropped.append(listener)

    def replace_engine(self, engine: ae.AnswerEngine, entrypoint: Any, source: Any = None, generation: int | None = None) -> None:
        """Atomically swap the engine; the answer-use counter retires its connector after old questions finish."""
        with self._lock:
            previous = self._engine
            engine.live = self._live
            self._engine, self._entry, self._source = engine, entrypoint, source
            self._generation = generation if generation is not None else self._store_generation()
            self._pair_version += 1
            connector = self._retire_locked(previous) if previous is not engine else None
        self._close_connector(connector)

    def disconnect(self, refusal: str) -> None:
        with self._lock:
            previous = self._engine
            self._engine, self._refusal = None, refusal
            self._source, self._generation = None, self._store_generation()
            self._pair_version += 1
            connector = self._retire_locked(previous)
        self._close_connector(connector)

    def _retire_locked(self, engine: Any) -> Any:
        connector = getattr(engine, "_connector", None)
        if connector is None:
            return None
        key = id(engine)
        if self._active_answer_uses.get(key, 0):
            self._retired_connectors[key] = connector
            return None
        return connector

    @staticmethod
    def _close_connector(connector: Any) -> None:
        if connector is not None:
            with contextlib.suppress(Exception):
                connector.close()

    def close_engines(self) -> None:
        with self._lock:
            connector = self._retire_locked(self._engine)
            self._engine, self._entry = None, None
            ready = [key for key in self._retired_connectors if not self._active_answer_uses.get(key)]
            connectors = [connector, *(self._retired_connectors.pop(key) for key in ready)]
        closed: set[int] = set()
        for item in connectors:
            if item is not None and id(item) not in closed:
                closed.add(id(item))
                self._close_connector(item)

    def forget(self, principal_id: str, release_id: str) -> None:
        """B7: the history dropped this turn: its record goes too (never one without the other)."""
        with self._lock:
            self._released.pop((principal_id, release_id), None)
            self._talk.pop((principal_id, release_id), None)
            self._fixed.pop((principal_id, release_id), None)

    def __init__(self, engine: ae.AnswerEngine | None, refusal: str | None, gate: Any = None, *, entrypoint: Any = None,
                 max_records: int | None = None, config_service: ConfigService | None = None,
                 documents_index_path: Path | None = None, pdf_selection: Callable[[], Any] | None = None, pdf_changed: Callable[[], Any] | None = None,
                 store: KnowledgeStore | None = None, source: Any = None) -> None:
        """`entrypoint`: the app's AnswerOrchestrator (fresh release identity, hide list in force, the store). Without it an answer
        that carries a handoff is never shown again (nothing to compare it with). `max_records`: release records kept (default:
        engine setting app_main.release_records_max); the oldest is dropped first and its answer is then no longer shown."""
        self._engine, self._refusal, self._gate, self._entry = engine, refusal, gate, entrypoint
        self._store, self._source = store, source
        self._generation = self._store_generation()
        self._pair_version = 0
        self._config_service = config_service
        self._pdf_selection = pdf_selection
        self._pdf_changed = pdf_changed
        self._documents_index_path = Path(documents_index_path) if documents_index_path is not None else None
        self._max = int(max_records if max_records is not None else ConfigService().engine_setting(_APP, "release_records_max"))
        self._released: collections.OrderedDict[tuple[str, str], _Release] = collections.OrderedDict()
        self._to_word: collections.OrderedDict[tuple[str, str], tuple] = collections.OrderedDict()
        self._lock = threading.Lock()
        self._dropped: list[Callable[[str, str], None]] = []  # B7: told when a record goes (the history drops its turn)
        # n12 F6: the fixed catalogue text of a "shown once" refusal, shown instead of it on every later display
        self._fixed: collections.OrderedDict[tuple[str, str], str] = collections.OrderedDict()
        # what each turn of a conversation read; kept beside the release records, which a "shown once" reply loses
        self._talk: collections.OrderedDict[tuple[str, str], tuple[str, _Release]] = collections.OrderedDict()
        self._asked_under: collections.OrderedDict[tuple[str, str], frozenset[str]] = collections.OrderedDict()
        self._retired_connectors: dict[int, Any] = {}
        self._active_answer_uses: dict[int, int] = {}
        self._live: Any = None  # live_switch.LiveSwitch, given to every engine that answers
        self._ai: Any = None  # ai-wire: the app's AiRunner (None = the calculated path only, as before)
        self.report_rule: Any = None  # (question, principal, engine) -> answer by an approved report rule, else None

    def use_live(self, switch: Any) -> None:
        with self._lock:
            self._live = switch
            if self._engine is not None:
                self._engine.live = switch

    def attach_ai(self, runner: Any) -> None:
        """ai-wire W1: the AI loop leads on whichever engine answers (a swapped engine included: the loop is built per question
        on the engine taken under the lock, never on an old one)."""
        self._ai = runner

    def warm_readings(self, principals: Sequence[str], done: set[str]) -> bool:
        """The model reads in advance the list each of these people starts a question with (at most
        `answer.stable_beginning_people` different lists). `done`: what it has read already (hashes, kept by the caller).
        False: not finished (a question came or too slow), to be tried again."""
        with self._lock:
            engine, ai = self._engine, self._ai
            if engine is None or ai is None:
                return True
            self._active_answer_uses[id(engine)] = self._active_answer_uses.get(id(engine), 0) + 1
        try:
            if not engine._plan_way.model_leads(ai):  # noqa: SLF001
                done.clear()  # the model is gone or off: what it had read is gone too
                return True
            setting = engine._service.engine_setting  # noqa: SLF001
            seconds, most = float(setting("answer", "stable_beginning_warm_seconds")), int(setting("answer", "stable_beginning_people"))
            lists: set[tuple[str, ...]] = set()
            slots, held = int(setting("answer", "stable_beginning_slots")), 0
            asked = engine._plan_way.waiting[1]  # noqa: SLF001 - who asked before their list was read comes first
            for principal in sorted(principals if asked in principals or not asked else (asked, *principals),
                                    key=lambda p: p != asked):
                if len(lists) >= most:
                    break
                texts = engine._plan_way.beginnings(principal, ai)  # noqa: SLF001
                if not texts or tuple(texts) in lists:
                    continue
                if lists and slots and held + len(texts) > slots:
                    break  # the server has no place left: a further list would push an earlier one out
                lists.add(tuple(texts))
                held += len(texts)
                for text in texts:
                    mark = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    if mark not in done or not getattr(ai, "has_read", lambda _text: True)(text):  # or its slot was taken
                        if not ai.warm(text, seconds):
                            return False  # a question came: again at the next look
                        done.add(mark)
            return True
        finally:
            with self._lock:
                left = self._active_answer_uses.get(id(engine), 0) - 1
                if left > 0:
                    self._active_answer_uses[id(engine)] = left
                    connector = None
                else:
                    self._active_answer_uses.pop(id(engine), None)
                    connector = self._retired_connectors.pop(id(engine), None)
            self._close_connector(connector)

    def server_starts(self) -> int:
        runner = self._ai
        return int(runner.server_starts()) if runner is not None else 0

    def forget_read(self) -> None:
        if self._ai is not None:
            self._ai.forget_read()

    def meanings_call(self, name: str, *args: Any) -> Any:
        """One call about saved meanings (`PlanWay.saved` / `forget` / `pairs` / `decide_pair` / `unpublish`) on the engine
        in use. None: no database."""
        with self._lock:
            engine = self._engine
            if engine is None:
                return None
            key = id(engine)
            self._active_answer_uses[key] = self._active_answer_uses.get(key, 0) + 1
        try:
            return getattr(engine._plan_way, name)(*args)  # noqa: SLF001
        except ConnectorSecurityError:  # these calls try their figures on the data: none while SQL Server is off
            connector = getattr(engine, "_connector", None)
            if not (isinstance(connector, ReadOnlySqlConnector) and connector.server_switched_off()):
                raise
            return {"pairs": None, "saved": []}.get(name, src.MSG_SERVER_LOCKED)
        finally:
            engine._tls.catalogue = None  # noqa: SLF001
            connector = None
            with self._lock:
                remaining = self._active_answer_uses.get(key, 0) - 1
                if remaining > 0:
                    self._active_answer_uses[key] = remaining
                else:
                    self._active_answer_uses.pop(key, None)
                    connector = self._retired_connectors.pop(key, None)
            self._close_connector(connector)

    def waiting(self) -> tuple[int, str]:
        engine = self._engine
        return engine._plan_way.waiting if engine is not None else (0, "")  # noqa: SLF001

    def before_learning(self, look: Callable[[], None]) -> None:
        if self._ai is not None:
            self._ai.before_learning = look

    def close_reading(self) -> None:
        if self._ai is not None:
            self._ai.close_reading()

    def cancel_ai(self, principal_id: str, *, without_ai: bool = False) -> int:
        """ai-wire W4: leaving the page or signing out stops this user's AI work (nothing of it is shown); "Answer without AI"
        (`without_ai`) stops it too and the same question is then answered by the calculated path. A running live query of
        this user ends as well."""
        stop = getattr(self._live, "stop", None)
        if stop is not None:
            stop(principal_id)
        runner = self._ai
        if runner is None:
            return 0
        return int(runner.cancel(principal_id, ai_reasons.WHY_WITHOUT if without_ai else ""))

    def ai_status(self) -> str:
        """"" when the AI leads questions now, else the id of the reason it would not (for the page's waiting line)."""
        runner = self._ai
        try:
            return str(runner.status()) if runner is not None else ai_reasons.WHY_OFF
        except Exception:
            return ai_reasons.WHY_NO_MODEL

    def model_state(self) -> tuple[str, str, bool]:
        """(model state id, model name, the switch "AI answers questions"), for the status page."""
        runner = self._ai
        if runner is None:
            return "", "", False
        return (*runner.model_state(), bool(runner.enabled()))

    def thinking_choice(self) -> tuple[bool, str, str]:
        """(users may choose, admin level, highest level), read fresh (W3)."""
        runner = self._ai
        if runner is None:
            return False, "", ""
        settings = runner.thinking()
        return settings.may_choose, runner.preselected_level(), settings.policy.max_level

    def ask(self, principal_id: str, conversation_id: str, question: str, *, without_ai: bool = False,
            thinking: str | None = None, search_documents: bool = False, learn: bool = True,
            source_change_pending: bool = False) -> ae.Answer:
        self.end_wording(principal_id)
        for attempt in range(2):
            with self._lock:
                engine, entrypoint, refusal, ai = self._engine, self._entry, self._refusal, self._ai
                version = self._pair_version
                generation = self._generation if source_change_pending else self._store_generation()
                if engine is not None:
                    key = id(engine)
                    self._active_answer_uses[key] = self._active_answer_uses.get(key, 0) + 1
            try:
                out = self._ask_locked(principal_id, conversation_id, question, engine, entrypoint, refusal,
                                       ai=ai, without_ai=without_ai, thinking=thinking,
                                       search_documents=search_documents, learn=learn, generation=generation,
                                       pair_version=version, check_generation=not source_change_pending)
                return out
            except _AnswerPairChanged:
                if attempt:
                    break
            finally:
                if engine is not None:
                    connector = None
                    with self._lock:
                        key = id(engine)
                        remaining = self._active_answer_uses.get(key, 0) - 1
                        if remaining > 0:
                            self._active_answer_uses[key] = remaining
                        else:
                            self._active_answer_uses.pop(key, None)
                            connector = self._retired_connectors.pop(key, None)
                    self._close_connector(connector)
        return ae.Answer(ar.REFUSAL, message_id=ae.pg.MSG_CHANGED)

    def _store_generation(self) -> int | None:
        return self._store.active_generation() if self._store is not None else None

    def _ask_locked(self, principal_id: str, conversation_id: str, question: str, engine: Any,
                    entrypoint: Any, refusal: str | None, *, ai: Any = None, without_ai: bool = False,
                    thinking: str | None = None, search_documents: bool = False, learn: bool = True,
                    generation: int | None = None, pair_version: int = 0, check_generation: bool = True) -> ae.Answer:
        state = self._state(entrypoint)  # read BEFORE the answer: a change saved while it is made never matches
        connector = getattr(engine, "_connector", None)

        def switched_off() -> bool:  # SQL Server switched off by the admin, before or while the question is answered
            if isinstance(connector, ReadOnlySqlConnector) and connector.server_switched_off():
                return True
            off = getattr(self._live, "server_off", None)  # a published layer of a server answers from a file
            return off is not None and off()

        access = self._access(principal_id)
        reach = self._reach(principal_id)
        try:
            kept = self._kept(entrypoint)
        except Exception:  # not readable: every column hidden at display time counts as new (fail closed)
            kept = frozenset()
        self._remember_asked(principal_id, question, entrypoint)
        from_closed = self._last_read_closed(principal_id, conversation_id, entrypoint)
        if from_closed and hasattr(engine, "forget_conversation"):  # nothing of a closed answer is continued
            engine.forget_conversation(principal_id, conversation_id)
        denied = engine.no_access(principal_id) if hasattr(engine, "no_access") else None
        if denied is not None:  # no right to any data: said before anything is read
            out = denied
        elif search_documents or (engine is None and self._pdf_index_ready()):
            out = self._pdf_answer(principal_id, question)
        elif engine is None:  # no usable source in the settings: never a number
            out = ae.Answer("refused", message_id=refusal)
        elif switched_off():
            out = ae.Answer("refused", message_id=src.MSG_SERVER_LOCKED)
        elif self.report_rule is not None and (ruled := self.report_rule(question, principal_id, engine)) is not None:
            out = ruled  # an approved calculation of a report, named in the question
        else:
            # OWN-28: an engine that takes `conversation_id` remembers its questions back per conversation
            takes = inspect.signature(engine.answer).parameters
            more: dict[str, Any] = {"conversation_id": conversation_id} if "conversation_id" in takes else {}
            if "generation" in takes:
                more["generation"] = generation
            if "learn" in takes:
                more["learn"] = learn
            if ai is not None and "ai" in takes:  # ai-wire: the AI loop leads inside the engine's own answer (same exits)
                more.update(ai=ai, without_ai=without_ai, thinking=thinking)
            try:
                out = engine.answer(question, principal_id, **more)
            except ConnectorSecurityError:
                if not switched_off():
                    raise
                out = ae.Answer("refused", message_id=src.MSG_SERVER_LOCKED)
            if switched_off():
                out = ae.Answer("refused", message_id=src.MSG_SERVER_LOCKED)
            with self._lock:
                pair_changed = pair_version != self._pair_version
            if pair_changed or (check_generation and generation is not None and self._store_generation() != generation):
                raise _AnswerPairChanged()
            # documents only when nothing was calculated and no question was asked back; a data question stays with numbers.
            # "nothing in the data is called that" and the model's "the tables do not hold this" are the replies a question
            # about the documents gets; with nothing found there, they stay
            if not switched_off() and (out.kind == ar.TEXT or out.message_id in (plan_way.NOTHING_CALLED, "CONFIRM-MISSING")) and out.handoff is None and not out.choices:
                quoted = self._web_answer(principal_id, question)
                if quoted is None and self._pdf_index_ready():
                    quoted = self._pdf_answer(principal_id, question, fallback=True)
                out = quoted or out
        if from_closed and out.message_id in ("FOLLOW-SAY-NOTHING-BEFORE", "FOLLOW-SAY-NOT-THOSE"):
            out = ae.Answer(ar.REFUSAL, message_id="FOLLOW-SAY-CLOSED", message=get_message("FOLLOW-SAY-CLOSED"))
        handoff = getattr(out, "handoff", None)
        columns: str | None = None
        if handoff is not None:
            try:
                columns = self._columns(handoff.pin.generation, out.resources, entrypoint)
            except Exception:
                columns = None
        # B1, the ONE place for every reply: an answer is kept with its handoff; a refusal with its dependencies (resources) is
        # kept and checked at every display like an answer; a refusal that names something (its text is more than the fixed
        # catalogue text of its id) but has no known dependencies is shown once only, later "no longer available".
        named = bool(_names_something(out) or getattr(out, "choices", ()))  # a button names a figure too (askback3)
        once = handoff is None and not out.resources and (named or bool(getattr(out, "note_texts", ())))
        # A refusal that is only the fixed catalogue text of its id reveals nothing, so it needs no rights to be shown. Without
        # this every denial would check the very right the user lacks and read "no longer available" instead of the denial.
        # notes are part of the released answer: they may name a group or a day, so an answer with notes needs the same rights
        notes = tuple(getattr(out, "note_texts", ()) or ())
        needed = tuple(out.resources) if handoff is not None or notes or named else ()
        release_id = secrets.token_urlsafe(18)
        dropped: list[tuple[str, str]] = []
        rows = self._row_rules_now(principal_id, out.resources)
        with self._lock:
            record = self._released[(principal_id, release_id)] = _Release(
                _shown_texts(out), needed, handoff, state, columns, once, notes,
                tuple(c.value for c in getattr(out, "choices", ())), access, kept, getattr(out, "quoted", ()),
                rows if needed else (), reach)
            # a turn that read nothing is kept too: its question may hold a value of a column closed later
            self._talk[(principal_id, release_id)] = (conversation_id, dataclasses.replace(
                record, resources=tuple(out.resources)))
            while len(self._talk) > self.max_records:
                self._talk.popitem(last=False)
            if getattr(out, "wording", None) is not None and self._ai is not None:
                self._to_word[(principal_id, release_id)] = out.wording
                while len(self._to_word) > self.max_records:
                    self._to_word.popitem(last=False)
            fixed = _fixed_form(out) if once else ""
            if fixed:
                self._fixed[(principal_id, release_id)] = fixed
            while len(self._released) > self.max_records:  # B7: the oldest goes first
                dropped.append(self._released.popitem(last=False)[0])
            while len(self._fixed) > self.max_records:
                self._fixed.popitem(last=False)
            for key in dropped:
                self._fixed.pop(key, None)
        for key in dropped:  # outside the lock: the history takes its own lock
            for listener in self._dropped:
                with contextlib.suppress(Exception):
                    listener(*key)
        return dataclasses.replace(out, release_id=release_id)

    def end_wording(self, principal_id: str) -> None:
        if self._ai is not None:
            self._ai.end_wording(principal_id)

    def wording_waits(self, release_id: str, principal_id: str) -> bool:
        runner = self._ai
        with self._lock:
            waits = (principal_id, release_id) in self._to_word
        return waits and runner is not None and runner.ready_adapter() is not None

    def word(self, principal_id: str, release_id: str) -> str:
        """The text of one released answer, written by the local model now; "" for none. The caller checks the rights to the
        answer before and after; names hidden now are checked here."""
        key = (principal_id, release_id)
        with self._lock:
            waiting = self._to_word.pop(key, None)
        runner = self._ai
        if waiting is None or runner is None:
            return ""
        item, settings, question = waiting
        result = runner.word(principal_id, lambda adapter: rw.word_result(
            adapter, item, settings, question, still_on=runner.words_on))
        if result is None or not runner.words_on():  # switched off while it was written: no text
            return ""
        try:
            hidden = tuple(self._entry.current_hidden_names()) if self._entry is not None else ()
        except Exception:
            return ""
        if hidden and kref.redact_answer_text(result.text, hidden) != result.text:
            return ""
        with self._lock:
            record = self._released.get(key)
            if record is None:
                return ""
            self._released[key] = dataclasses.replace(record, texts=(*record.texts, result.text))
        return result.text

    def _pdf_index_ready(self) -> bool:
        return (self._documents_index_path is not None and self._documents_index_path.is_file()
                and self._pdf_selection is not None and self._pdf_selection() is not None)

    def _web_answer(self, principal_id: str, question: str) -> ae.Answer | None:
        """Sentences of the web pages of the published layer, quoted with address and read time; never calculated, never
        given to a model, and nothing is fetched here. None: no page, no passage, or no right (the right of the layer)."""
        from autorag.engine import doc_index, layer_publish, pdf_library

        service, store = self._config_service, self._store
        if service is None or store is None or self._gate is None or not hasattr(store, "gen_dir"):
            return None
        try:
            record = layer_publish.served_record(store)
            if record is None:
                return None
            index_path = store.gen_dir(store.active_generation()) / layer_publish.WEB_PASSAGES
            resources = (str(record["source_id"]),)
            if not index_path.is_file() or not self._gate.check(principal_id, resources).allowed:
                return None
            hits = pdf_library.search_pdf_passages(index_path, question, svc=service,
                                                   principal=doc_index.Principal(principal_id, frozenset(), True))
            if not hits:
                return None
            lines = [service.get_message("UI-WEB-FOUND")]
            for hit in hits:
                read_at, _, address = str(hit.source_path).partition(" ")
                lines.append(service.get_message("UI-WEB-PASSAGE", address=address, passage=hit.text,
                                                 read=pdf_library.date_time_text(read_at, service.get_message)))
            return _PdfAnswer(ar.TEXT, text="\n\n".join(lines), resources=resources)
        except Exception as exc:  # noqa: BLE001 - the engine's own answer stays
            _LOG.warning("web_search_failed error_type=%s", type(exc).__name__)
            return None

    def _pdf_answer(self, principal_id: str, question: str, *, fallback: bool = False) -> ae.Answer | None:
        """Quoted passages with file and page; never calculated, never given to a model. The right is the same kind of grant as
        for a table (rights page). `fallback`: only an answer with passages, else None (the engine's own answer stays)."""
        from autorag.engine import doc_index, pdf_library

        service = self._config_service
        nothing = None if fallback or service is None else ae.Answer(
            ar.TEXT, message_id="UI-PDF-NO-PASSAGES", text=service.get_message("UI-PDF-NO-PASSAGES"))
        if service is None:
            return None if fallback else ae.Answer(ar.REFUSAL, message_id="MSG-ACL-01")
        try:
            chosen = self._pdf_selection() if self._pdf_selection is not None else None
            # nothing was read: the same true reason for everybody, before any right is asked (rights are not the reason)
            unread = getattr(chosen, "problem", "")
            if chosen is None or self._documents_index_path is None or not self._documents_index_path.is_file():
                unread = unread or pdf_library.NOTHING_READ
            if unread:
                return None if fallback else ae.Answer(ar.REFUSAL, message_id=unread, message=service.get_message(unread))
            if self._gate is None or not self._gate.check(principal_id, (chosen.resource,)).allowed:
                # the same words for every question: nothing about the files can be probed
                return None if fallback else ae.Answer(ar.REFUSAL, message_id="MSG-ACL-01",
                                                       message=service.get_message("MSG-ACL-01"))
            index_path = self._documents_index_path
            stale: dict[Path, bool] = {}
            read: dict[Path, tuple[Any, ...]] = {}

            def current(hit: Any, stamps: Mapping[str, tuple[Any, ...]]) -> bool:
                """Ticked, still there and still the file that was read. A changed one is remembered and never quoted."""
                if not hit.source_path:
                    return False
                path = Path(hit.source_path).resolve(strict=False)
                if path not in chosen.paths or not path.is_file():
                    return False
                if path not in stale:
                    read[path] = stamps.get(str(path), ())
                    stale[path] = not pdf_library.still_read(path, read[path] or None)
                return not stale[path]

            hits = pdf_library.search_pdf_passages(index_path, question, svc=service, keep=current,
                                                   principal=doc_index.Principal(principal_id, frozenset(), True))
            later = any(stale.values()) and self._pdf_changed is not None and self._pdf_changed() is False
            notes = [service.get_message("UI-PDF-CHANGED-LATER" if later else "UI-PDF-CHANGED", file=path.name)
                     for path, old in stale.items() if old]
            used = [Path(hit.source_path).resolve(strict=False) for hit in hits]
            lines = [service.get_message("UI-PDF-PASSAGE", file=path.name, page=hit.section_label, passage=hit.text,
                                         read=pdf_library.date_time_text(read[path][3], service.get_message))
                     for hit, path in zip(hits, used)]
            if not lines and not notes:
                return nothing
            found = [service.get_message("UI-PDF-FOUND-IN-DOCUMENTS"), *lines] if lines else []
            # the right travels with the answer: checked again before the first display and at every later one
            return _PdfAnswer(ar.TEXT, text="\n\n".join(found + notes), resources=(chosen.resource,),
                              quoted=tuple((str(path), read[path]) for path in dict.fromkeys(used)))
        except Exception as exc:  # noqa: BLE001 - said as a fault, never as "nothing found"
            _LOG.warning("pdf_search_failed error_type=%s", type(exc).__name__)
            return None if fallback else ae.Answer(ar.REFUSAL, message_id="UI-PDF-SEARCH-FAILED",
                                                   message=service.get_message("UI-PDF-SEARCH-FAILED"))

    def can_release(self, principal_id: str, answer: Any) -> bool:
        def value(name: str) -> str:
            return str((answer.get(name, "") if isinstance(answer, Mapping) else getattr(answer, name, "")) or "")

        key = (principal_id, value("release_id"))
        with self._lock:
            record = self._released.get(key)
            if record is not None and record.once and value("text") in record.texts:
                self._released.pop(key, None)  # B1: shown this once, never again
        if record is None or value("text") not in record.texts:
            return False
        shown = answer.get("note_texts") if isinstance(answer, Mapping) else getattr(answer, "note_texts", ())
        if not set(map(str, shown or ())) <= set(map(str, record.notes)):  # a record vouches only for its own notes
            return False
        offered = answer.get("choices") if isinstance(answer, Mapping) else getattr(answer, "choices", ())
        values = {str(c["value"] if isinstance(c, Mapping) else getattr(c, "value", c)) for c in (offered or ())}
        if not values <= set(record.choices):
            return False
        try:
            return not self._why_not_valid(principal_id, record)
        except Exception:  # anything that can not be read now: not shown
            return False

    def release_reason(self, principal_id: str, answer: Any) -> str:
        """Why `can_release` refuses this answer: "rights", "closed", "changed", "record" (the text is not the released one) or
        "gone" (no release record); "" when it does not refuse for one of these. Said to the person, never used to decide."""
        def value(name: str) -> str:
            return str((answer.get(name, "") if isinstance(answer, Mapping) else getattr(answer, name, "")) or "")

        with self._lock:
            record = self._released.get((principal_id, value("release_id")))
        if record is None:
            return "gone"
        if value("text") not in record.texts:
            return "record"
        try:
            return self._why_not_valid(principal_id, record)
        except Exception:
            return "changed"

    def _row_rules_now(self, principal_id: str, resources: Sequence[str]) -> Any:
        """This person's row rule for each table or column used; `_Unknown` when it can not be read."""
        read = getattr(self._gate, "row_filter", None)
        if not callable(read):
            return ()
        try:
            return tuple((str(r), "" if (rule := read(principal_id, str(r))) is None else rule.sql()) for r in resources)
        except Exception:
            return _Unknown()

    def export_release(self, principal_id: str, release_id: str) -> dict[str, Any] | None:
        """The release record of one shown answer as the chat store keeps it: what `_why_not_valid` compares with, and a
        fingerprint of each shown text. None when something could not be read: that answer is not shown after a restart."""
        with self._lock:
            key = (principal_id, release_id)
            record, talk, fixed = self._released.get(key), self._talk.get(key), self._fixed.get(key, "")
        if record is None:
            return None
        if any(isinstance(item, _Unknown) for item in (record.access, record.reach, record.rows, *record.state)):
            return None
        handoff, held = record.handoff, None
        if handoff is not None:
            held = {"question": handoff.question, "generation": handoff.pin.generation,
                    "sources": [source for source, _ in handoff.freshness], "resource_ids": list(handoff.resource_ids),
                    "identity": dataclasses.asdict(handoff.cache_identity)}
        data = {"person": principal_id, "layer": handoff.pin.generation if handoff is not None else self._store_generation(),
                "tables_columns": list(record.resources), "rows": record.rows,
                "fingerprint": [_fingerprint(text) for text in record.texts], "state": record.state, "columns": record.columns,
                "once": record.once, "notes": record.notes, "choices": record.choices, "access": record.access, "reach": record.reach,
                "kept": sorted(record.kept), "quoted": record.quoted, "fixed": fixed, "handoff": held,
                "read": list(talk[1].resources if talk is not None else record.resources)}
        return json.loads(json.dumps(data))

    @staticmethod
    def _from_stored(data: Mapping[str, Any], texts: tuple[str, ...]) -> _Release:
        def tup(value: Any) -> Any:
            return tuple(tup(item) for item in value) if isinstance(value, (list, tuple)) else value

        handoff, held = None, data["handoff"]
        if held is not None:
            identity = rc.CacheIdentity(**{name: tup(value) for name, value in held["identity"].items()})
            handoff = rc.AnswerHandoff(
                question=held["question"], principal_id=identity.principal_id,
                authorization=rc.AuthorizationSnapshot(identity.principal_id, identity.effective_role_scope, identity.acl_version,
                                                       True),
                pin=rc.GenerationPin(held["generation"], ""), source_watermarks=identity.source_watermarks,
                cache_identity=identity, freshness=tuple((source, None) for source in held["sources"]),
                resource_ids=tuple(held["resource_ids"]))
        return _Release(texts, tup(data["tables_columns"]), handoff, tup(data["state"]), data["columns"], bool(data["once"]),
                        tup(data["notes"]), tup(data["choices"]), tup(data["access"]), frozenset(tup(data["kept"])),
                        tup(data["quoted"]), tup(data["rows"]), tup(data.get("reach")))

    def restore_release(self, principal_id: str, conversation_id: str, answer: Any, data: Mapping[str, Any]) -> None:
        """A stored record, its keyed hash already checked by the store, back into the registry `can_release` reads. A record in
        memory stands; a "shown once" reply is never shown again; only a text with the stored fingerprint counts as released."""
        if data.get("person") != principal_id:
            return
        release_id = str(answer.get("release_id", "") or "")
        texts = tuple(t for t in (str(answer.get("text", "") or ""), str(answer.get("worded_text", "") or ""))
                      if t and _fingerprint(t) in data["fingerprint"])
        record = self._from_stored(data, texts)
        key = (principal_id, release_id)
        with self._lock:
            if key in self._released:
                return
            self._talk.setdefault(key, (conversation_id, dataclasses.replace(record, resources=tuple(data["read"]))))
            if data["fixed"]:
                self._fixed[key] = data["fixed"]
            if not record.once:
                self._released[key] = record
            for held in (self._released, self._talk, self._fixed):
                while len(held) > self.max_records:
                    held.popitem(last=False)

    def private_text(self, text: str) -> str:
        """A text a person typed, as another person may read it: the privacy filter and the names hidden now."""
        hidden = tuple(self._entry.current_hidden_names()) if self._entry is not None else ()
        if self._gate is not None:
            return str(self._gate.mask_output(text, hidden_names=hidden))
        return pg.PolicyGate.redact_names(text, hidden)

    def since_notes(self, principal_id: str, answer: Any) -> list[str]:
        """What has happened to the quoted files since this answer (changed, moved, gone): the passage stays as a record and
        says so. Looking starts no new reading."""
        from autorag.engine import pdf_library

        release_id = str((answer.get("release_id", "") if isinstance(answer, Mapping) else getattr(answer, "release_id", "")) or "")
        with self._lock:
            record = self._released.get((principal_id, release_id))
        if record is None or self._config_service is None:
            return []
        return [self._config_service.get_message("UI-PDF-CHANGED-SINCE", file=Path(path).name)
                for path, stamp in record.quoted if not pdf_library.still_read(Path(path), stamp)]

    def fixed_text(self, principal_id: str, answer: Any) -> str:
        """n12 F6: for a "shown once" refusal (it named something but has no dependencies) the fixed catalogue text of its id, with
        no name, word, list or note: what every later display shows instead of it, whatever the rights are now (it tells nothing).
        "" for every other answer, which stays as it is ("no longer available" when it may not be shown)."""
        release_id = str((answer.get("release_id", "") if isinstance(answer, Mapping) else getattr(answer, "release_id", "")) or "")
        with self._lock:
            return self._fixed.get((principal_id, release_id), "")

    def closed_conversations(self, principal_id: str, stored: Callable[[], Sequence[tuple[str, Any]]] | None = None
                             ) -> frozenset[str]:
        """The conversations with a turn that used a column closed since: their questions (typed, or a button's text) may
        hold what was closed. Unreadable = every one of them. `stored`: (conversation, release record or None) of the chats
        kept over a restart; read only while a column is closed, and a turn without a record counts as one that read nothing."""
        with self._lock:
            turns = [talk for (who, _), talk in self._talk.items() if who == principal_id]
            entrypoint = self._entry
        try:
            now = self._kept(entrypoint)
        except Exception:
            if stored is not None:
                raise  # the caller then hides every question
            return frozenset(ident for ident, _ in turns)
        if stored is not None and now:
            for ident, data in stored():
                if data is None:
                    turns.append((ident, _Release((), (), None, (None, None), None)))
                else:
                    turns.append((ident, dataclasses.replace(self._from_stored(data, ()), resources=tuple(data["read"]))))
        return frozenset(ident for ident, record in turns if self._read_closed(record, now))

    def _last_read_closed(self, principal_id: str, conversation_id: str, entrypoint: Any) -> bool:
        """Whether the last turn of this conversation that read data used a column closed since."""
        with self._lock:
            last = next((record for (who, _), (ident, record) in reversed(self._talk.items())
                         if who == principal_id and ident == conversation_id and record.resources), None)
        if last is None:
            return False
        try:
            return self._read_closed(last, self._kept(entrypoint))
        except Exception:
            return True

    @staticmethod
    def _read_closed(record: _Release, now: frozenset[tuple[str, ...]]) -> bool:
        """A column closed since the reply was made was read by it; a reply with buttons names members and carries its tables."""
        closed = {path[:-1] if path[-1].startswith("\0") else path for path in now - record.kept}
        used = [tuple(str(r).split("/")[1:]) for r in record.resources]
        if not used:  # read nothing (a refusal): hidden once anything open when it was typed is closed
            return bool(closed)
        return any(path in closed for path in used) or bool(record.choices) and any(
            path == column[:-1] for path in used for column in closed)

    def shown_question(self, principal_id: str, question: str) -> str:
        """A question as the history list and the transcript show it: the hidden label when it holds a name (or a word of a name)
        that was hidden AFTER it was asked; an unreadable hide list hides it too. A name already hidden when the person typed it
        stays as typed: a label in its place would tell them that they guessed a hidden name."""
        try:
            hidden = tuple(self._entry.current_hidden_names()) if self._entry is not None else ()
        except Exception:
            return get_message(ae._HIDDEN_LABEL)  # noqa: SLF001 - the one hidden label id
        with self._lock:
            when_asked = self._asked_under.get((principal_id, question), frozenset())
        hidden = tuple(name for name in hidden if str(name) not in when_asked)
        if not hidden:
            return question
        words = {w.casefold() for name in hidden for w in re.split(r"[\W_]+", str(name)) if w}
        if any(part.casefold() in words for part in re.split(r"[\W_]+", question) if part) or \
                kref.redact_answer_text(question, hidden) != question:
            return get_message(ae._HIDDEN_LABEL)  # noqa: SLF001
        return question

    def _remember_asked(self, principal_id: str, question: str, entrypoint: Any) -> None:
        """The names hidden when this question was typed (`shown_question`); unreadable = none remembered, so all count."""
        try:
            names = frozenset(str(n) for n in entrypoint.current_hidden_names()) if entrypoint is not None else frozenset()
        except Exception:
            names = frozenset()
        with self._lock:
            self._asked_under[(principal_id, question)] = names
            while len(self._asked_under) > self.max_records:
                self._asked_under.popitem(last=False)

    def _state(self, entrypoint: Any = None) -> tuple[Any, Any]:
        """(mask setting, hide-list key) in force now; a value that can not be read is `_Unknown` (never equal)."""
        mask: Any
        try:
            masking = getattr(self._gate, "masking", None)
            mask = bool(masking()) if callable(masking) else None
        except Exception:
            mask = _Unknown()
        hidden: Any
        try:
            hidden = entrypoint.hidden_names_key(entrypoint.current_hidden_names()) if entrypoint is not None else None
        except Exception:
            hidden = _Unknown()
        return mask, hidden

    def _access(self, principal_id: str) -> Any:
        """The access identity an answer handoff carries (roles and rights version); `_Unknown` when it can not be read."""
        try:
            now = self._gate.check(principal_id, ())
            return now.effective_role_scope, now.acl_version
        except Exception:
            return _Unknown()

    def _reach(self, principal_id: str) -> Any:
        """`PolicyGate.reach` for this person; None without it, `_Unknown` when it can not be read."""
        read = getattr(self._gate, "reach", None)
        if not callable(read):
            return None
        try:
            return read(principal_id)
        except Exception:
            return _Unknown()

    def _no_narrower(self, principal_id: str, record: _Release) -> bool:
        """The rights version or the roles moved: True only when nothing this reply used was taken from the person. What can
        not be compared counts as taken."""
        then, now = record.reach, self._reach(principal_id)
        if any(value is None or isinstance(value, _Unknown) for value in (then, now)):
            return False
        denied = set(now[1]) - set(then[1])
        if record.choices:  # what its buttons name is not recorded one by one: nothing anywhere may have been taken
            return bool(record.resources) and not denied and set(then[0]) <= set(now[0])
        used = [str(r) for r in record.resources]
        return not any(path == r or path.startswith(r + "/") for path in denied for r in used)

    @staticmethod
    def _kept(entrypoint: Any) -> frozenset[tuple[str, ...]]:
        """The columns the admin keeps hidden now, or opened and took back, as (table parts..., column)."""
        generation = entrypoint.store.active_generation() if entrypoint is not None else None
        if generation is None:
            return frozenset()
        with entrypoint.store.reader_for(generation) as reader:
            decided = kb.confirmations_from_items(reader.read_items())
        kept = gm.kept_hidden(decided) | {tuple(c.subject.rsplit(".", 1)) for c in decided
                                          if c.kind == am.Q_OPENED and c.choice == gm.OPENED_CLOSED}
        closings = []  # every closing ever, each new: an answer from before it stays closed when the column is opened again
        for c in decided:
            if c.kind == am.Q_CLOSED:
                table, column = c.subject.rsplit(".", 1)
                closings.append((*table.split("."), column, "\0" + c.choice))
        return frozenset([*((*table.split("."), column) for table, column in kept), *closings])

    @classmethod
    def _uses_hidden(cls, record: _Release, entrypoint: Any) -> bool:
        """Whether a stored reply may hold a column the admin hid SINCE it was made. A reply with buttons or notes names members
        or days and carries its tables only: a newly hidden column of such a table drops it too."""
        hidden = {path[:-1] if path[-1].startswith("\0") else path for path in cls._kept(entrypoint) - record.kept}
        used = [tuple(str(r).split("/")[1:]) for r in record.resources]
        if any(path in hidden for path in used):
            return True
        return bool(record.choices or record.notes) and any(path == column[:-1] for path in used for column in hidden)

    def _columns(self, generation: int, resources: Sequence[str], entrypoint: Any = None) -> str:
        """The classification key of the columns used: the G5 tags and the admin's accepted review tags of `generation`."""
        store = (entrypoint or self._entry).store
        with store.reader_for(generation) as reader:
            items = reader.read_items()
        sources = {str(r).split("/", 1)[0] for r in resources}
        accepted = {sid: dict(src_review.accepted(items, sid).get("columns") or {}) for sid in sources}
        return kref.used_column_key(store, generation, resources, accepted)

    def rights_epoch(self) -> str | None:
        return self._gate.epoch() if self._gate is not None else None

    def coordination_lock(self) -> Any:
        return SETTINGS_LOCK

    def _why_not_valid(self, principal_id: str, record: _Release) -> str:
        """The one release check: "" = may be shown now, else why not."""
        with self._lock:
            entrypoint = self._entry
        if record.state != self._state(entrypoint):
            return "changed"
        if (record.resources or record.choices) and record.access != self._access(principal_id) \
                and not self._no_narrower(principal_id, record):
            return "rights"
        if record.resources and (self._gate is None or not self._gate.check(principal_id, record.resources).allowed):
            return "rights"
        if record.resources and record.rows != self._row_rules_now(principal_id, record.resources):
            return "rights"  # a row rule changed since
        if record.resources and entrypoint is not None and self._uses_hidden(record, entrypoint):
            return "closed"
        if record.handoff is None:
            return ""
        if entrypoint is None or record.columns is None:
            return "changed"
        fresh = entrypoint.release_identity(record.handoff)
        if isinstance(fresh, str):  # prepare would refuse now
            return "rights" if fresh.startswith("MSG-AC") else "changed"
        before = record.handoff.cache_identity
        fixed = ("principal_id", "mask_enabled", "hidden_names_key", "approved_sources", "mode")  # roles, version: see above
        if any(getattr(fresh, name) != getattr(before, name) for name in fixed):
            return "changed"
        if (fresh.knowledge_generation, fresh.source_watermarks) == (before.knowledge_generation, before.source_watermarks):
            return ""
        same = self._columns(fresh.knowledge_generation, record.resources, entrypoint) == record.columns  # a refresh
        return "" if same else "changed"


def _names_something(out: ae.Answer) -> bool:
    """A refusal whose shown text is more than the fixed catalogue text of its id (it was filled with a name or a word)."""
    if not out.message_id:
        return bool(out.text)
    shown = out.text or out.message
    return bool(shown) and shown != ae._fieldless_text(out.message_id)  # noqa: SLF001 - the one fixed-text reader


def _fixed_form(out: ae.Answer) -> str:
    """n12 F6: the fixed catalogue text of a refusal's id (ae._fieldless_text, the reader of _names_something); the unknown-figure
    reply in the form the engine gives when it has no measure to list. "" when there is none (everything stays as before)."""
    if not out.message_id:
        return ""
    if out.message_id == "W2-CHAT-TALK":  # talk may list tables, so it is shown once; saved it reads so, with no reason line
        return get_message("w2.chat.talk_saved")
    text = ae._fieldless_text(out.message_id)  # noqa: SLF001 - the one fixed-text reader
    if not text and out.message_id == ae.MSG_NOTHING_FOUND:
        with contextlib.suppress(Exception):
            text = get_message(out.message_id, suggestions="")
    return text


def _shown_texts(out: ae.Answer) -> tuple[str, ...]:
    """The texts the web layer may show for an answer: its text, else its message, else the catalogue text of its id."""
    texts = [t for t in (out.text, out.message, out.worded_text, *out.exact_values) if t]
    if out.message_id:
        texts.append(out.message_id)
        with contextlib.suppress(Exception):
            texts.append(ConfigService().get_message(out.message_id))
    return tuple(dict.fromkeys(texts))


# set by the admin page's own routes only: everything else (the Build's steps, reports, learning) uses a decision at once
_DRAFTING: ContextVar[bool] = ContextVar("admin_drafting", default=False)
_VIEW: ContextVar[dict[Any, Any] | None] = ContextVar("admin_view", default=None)


def _said_at() -> str:
    """A No or a take-back carries its time: said twice it is still a newer closing (`knowledge_build._revisions`)."""
    return datetime.now(timezone.utc).isoformat()


def _checked_click(method: Callable[..., Any]) -> Callable[..., Any]:
    """One click of the admin: what it drafts counts as checked over the layer in use when it began."""
    @functools.wraps(method)
    def run(self: Any, *args: Any, **kwargs: Any) -> Any:
        with kb.validating(self.store):
            return method(self, *args, **kwargs)

    return run


def _once_per_view(method: Callable[..., Any]) -> Callable[..., Any]:
    """While one page is made (`AdminKnowledge.one_view`), a question asked again gets the same answer without new work."""
    @functools.wraps(method)
    def run(self: Any, *args: Any) -> Any:
        view = _VIEW.get()
        if view is None:
            return method(self, *args)
        key = (id(self), method.__name__, args)
        if key not in view:
            view[key] = method(self, *args)
        return view[key]

    return run


class AdminKnowledge:
    """What the admin pages read from the active knowledge layer: the data source and its tables (rights boxes). Names only,
    never a value; hidden tables are left out."""

    def __init__(self, store: KnowledgeStore, source_id: str, config_service: ConfigService, gate: Any = None, *,
                 model_provider: Callable[[int | None], Any] | None = None, pack: Mapping[str, Any] | None = None) -> None:
        self.store, self.source_id, self._svc, self._gate = store, source_id, config_service, gate
        self._model_provider, self._pack = model_provider, pack or {}

    @contextlib.contextmanager
    def drafting(self) -> Iterator[None]:
        """Inside: a Yes or a choice waits for `publish_changes`; a hide, a No or a take-back is still used at once."""
        token = _DRAFTING.set(True)
        try:
            yield
        finally:
            _DRAFTING.reset(token)

    @contextlib.contextmanager
    def one_view(self) -> Iterator[None]:
        token = _VIEW.set({})
        try:
            yield
        finally:
            _VIEW.reset(token)

    @_once_per_view
    def _items(self, generation: int) -> tuple[Any, ...]:
        """The items of one generation for the page (parsing them takes half a second); read only."""
        with self.store.reader_for(generation) as reader:
            return tuple(reader.read_items())

    def waiting(self) -> int:
        return len(kb.read_draft(self.store))

    def unreadable(self) -> bool:
        return kb.draft_damaged(self.store)

    def discard_unreadable(self) -> str:
        kb.discard_damaged(self.store)
        return "saved"

    def refused(self) -> bool:
        return kb.draft_note(self.store, kb.REFUSED)

    def replaced(self) -> bool:
        return kb.draft_note(self.store, kb.REPLACED)

    def kept(self) -> bool:
        return kb.draft_note(self.store, kb.KEPT)

    def _note_kept(self, kind: str, subject: str) -> None:
        """A change used at once was refused: say that the earlier waiting one is still there."""
        if subject in self._draft(kind):
            kb.set_draft_note(self.store, kb.KEPT)

    def publish_changes(self) -> str:
        """"saved" (also when nothing waits), "UI-DRAFT-DAMAGED" or a message id; then the waiting decisions stay."""
        try:
            kb.publish_draft(self.store)
        except kb.DraftUnreadable:
            return "UI-DRAFT-DAMAGED"
        except StoreRefusedError as exc:
            return exc.message_id
        return "saved"

    def _draft(self, kind: str) -> dict[str, Any]:
        return {c.subject: c for c in kb.read_draft(self.store) if c.kind == kind}

    def _with_draft(self, build: Any) -> Any:
        """The model as the page shows it: the published one with the waiting decisions marked on it (no recalculation;
        what only follows from them appears after the publish)."""
        columns, links = self._draft(gm.Q_MEASURE), self._draft(am.Q_LINK)
        if build is None or not (columns or links):
            return build
        return dataclasses.replace(
            build,
            proposals=tuple(dataclasses.replace(p, decision=columns[p.subject].choice, decided_by=columns[p.subject].by)
                            if p.subject in columns else p for p in build.proposals),
            link_states=tuple(dataclasses.replace(s, state=am.L_CONFIRMED, clear=False, can_accept=False)
                              if s.subject in links else s for s in build.link_states))

    @_once_per_view
    def resources(self) -> list[tuple[str, str]]:
        """(ACL path, label): the source itself, then every table of its structure in the active generation."""
        generation = self.store.active_generation()
        if generation is None:
            return []
        snapshot = kb.read_structure(self.store, generation, self.source_id)
        if snapshot is None:
            return [(self.source_id, self.source_id)]
        tables = kb.allowed_tables(snapshot, kb.read_hidden_names(self.store, generation))
        return [(self.source_id, self.source_id)] + [(f"{self.source_id}/{t.replace('.', '/')}", t) for t in tables]

    def may_see_any(self, principal_id: str, paths: Sequence[str]) -> bool:
        """Whether the rights rules give this user at least one of the tables (`resources()`; the first path is the source)."""
        return self._gate is not None and any(self._gate.check(principal_id, (path,)).allowed for path in paths[1:])

    @_once_per_view
    def review(self, principal_id: str = "") -> dict[str, Any]:
        """The source review of the active generation for the "Confirm data" page: {"open", "fingerprint", "columns": [(column,
        current tag, proposed tag)], "bindings": [(pack field, table.column)], "undecided": [column name, or "" when this admin has
        no right to it]}. Names and tags only; an entry that names a hidden table, column or field is left out of "columns" and
        "bindings" (the button does not confirm it); such a column is listed under "undecided" and stays hidden."""
        generation = self.store.active_generation()
        if generation is None:
            return {"open": False, "fingerprint": "", "columns": [], "bindings": [], "undecided": [], "doubtful": []}
        review = src_review.read_reviews(self.store, generation).get(self.source_id) or {}
        accepted = src_review.accepted(self._items(generation), self.source_id)
        visible, places = src_review.on_page(review, kb.read_hidden_names(self.store, generation))
        tags = kref.read_column_tags(self.store, generation, self.source_id)
        waiting = set(review.get(src_review.NEW_KEY) or ()) - set(accepted.get("columns") or {})  # found by an update
        doubtful = [(f, p) for f, p in places.items() if f in set(review.get(src_review.DOUBTFUL_KEY) or ())
                    and (accepted.get("bindings") or {}).get(f) != p]
        places = {f: p for f, p in places.items() if f not in set(review.get(src_review.DOUBTFUL_KEY) or ())}
        columns = [(path, kref.TAG_UNCHECKED if path in waiting else tags.get(path, kref.TAG_UNCHECKED), tag)
                   for path, tag in visible.items()]
        undecided = [path if self._may_see(principal_id, path) else ""
                     for path in sorted(review.get("columns") or {}) if path not in visible]
        fingerprint = str(review.get("fingerprint", ""))
        return {"open": bool(review) and accepted.get("fingerprint") != fingerprint, "fingerprint": fingerprint,
                "columns": columns, "bindings": list(places.items()), "undecided": undecided, "doubtful": doubtful}

    def _may_see(self, principal_id: str, path: str) -> bool:
        """The rights rules decide, as for any reading: path "schema.table/column" of this source. No gate = nobody may."""
        table, _, column = path.rpartition(kref.COLUMN_PATH_SEPARATOR)
        resource = "/".join((self.source_id, *table.split(".", 1), column))
        return self._gate is not None and self._gate.check(principal_id, (resource,)).allowed

    def _fitting_pack(self, snapshot: Any) -> Mapping[str, Any]:
        share = float(self._svc.engine_setting("generated_measures", "pack_min_fit"))
        return self._pack if am.pack_fits(self._pack, snapshot, share) else {}

    @_once_per_view
    def columns(self, principal_id: str) -> dict[str, Any]:
        """The "Columns" list of the Confirm data page: {"tables": [(table, [column entry])], "protected": [name or ""],
        "pack_dropped": bool}. Names, types and words only, never a value; hidden names are in no entry."""
        out: dict[str, Any] = {"tables": [], "table_sizes": [], "protected": [], "pack_dropped": False}
        generation = self.store.active_generation()
        snapshot = kb.read_structure(self.store, generation, self.source_id) if generation is not None else None
        if snapshot is None:
            return out
        pack = self._fitting_pack(snapshot)
        out["pack_dropped"] = bool(self._pack) and not pack
        hidden = kb.read_hidden_names(self.store, generation)
        build = self._build()
        draft = self._draft(gm.Q_MEASURE)
        decided = {c.subject: c for c in kb.confirmations_from_items(self._items(generation)) if c.kind == gm.Q_MEASURE}
        decided.update(draft)
        visible = kb.allowed_tables(snapshot, hidden)
        listed = {p.subject: p for p in gm.list_proposals(build)}
        for table in snapshot.tables:
            plan = am.physical_name(snapshot.dialect, table.schema_name, table.name)
            if plan not in visible:  # allowed_tables names the tables as plans spell them, hidden ones out
                continue
            out["table_sizes"].append((plan, table.row_count))
            entries = []
            for column in table.columns:
                subject = f"{plan}.{column.name}"
                proposal = listed.get(subject)
                if src_review.redacted(column.name, hidden):
                    continue
                path = f"{table.schema_name}.{table.name}{kref.COLUMN_PATH_SEPARATOR}{column.name}"
                if proposal is None or (proposal.kind == gm.P_FEW_VALUES and not self._may_see(principal_id, path)):
                    out["protected"].append(f"{plan}.{column.name}" if self._may_see(principal_id, path) else "")
                    continue
                decision = decided.get(subject)
                same_kind = decision is not None and (not decision.column_kind or
                                                      decision.column_kind == gm.base_type(column.type_name))
                choice = decision.choice if same_kind and decision.choice != gm.WITHDRAWN else ""
                if proposal.kind == gm.P_RESULT:  # an old Yes that no longer holds reads as not decided
                    choice = proposal.decision
                entries.append({"proposal": proposal, "type": str(column.type_name or ""),
                                "words": tuple(decision.words) if decision is not None and choice else (),
                                "time_column": decision.time_column if decision is not None and choice else "",
                                "choice": choice, **({"waiting": True} if subject in draft else {})})
            # price times quantity of this table: offered beside its columns, only when both columns are listed
            names = {e["proposal"].column for e in entries}
            for proposal in listed.values():
                if proposal.table == plan and (proposal.kind == gm.P_NAMES or proposal.column == "*persons" or (
                        proposal.kind == gm.P_PRODUCT and set(proposal.column.split("*")) <= names)):
                    stored = proposal.decision
                    entries.append({"proposal": proposal, "type": "decimal", "words": (), "time_column": "", "choice": stored,
                                    **({"waiting": True} if proposal.subject in draft else {})})
            if entries:
                out["tables"].append((plan, entries))
        return out

    @_once_per_view
    def _build(self) -> Any:
        generation = self.store.active_generation()
        snapshot = kb.read_structure(self.store, generation, self.source_id) if generation is not None else None
        if snapshot is None:
            raise ValueError(self.source_id)
        return self._with_draft(gm.current_build(self.store, self.source_id, config_service=self._svc,
                                                 pack=self._fitting_pack(snapshot),
                                                 hidden_names=kb.read_hidden_names(self.store, generation)))

    @_checked_click
    def choose(self, subject: str, choice: str, *, by: str, name: str, words: Sequence[str], time_column: str) -> str:
        """One column's decision (also a change): "saved" or a message id (nothing stored)."""
        try:
            build = self._build()
            found = next((p for p in gm.list_proposals(build) if p.subject == subject), None)
            if found is not None and found.kind == gm.P_FEW_VALUES and choice != gm.HIDDEN:
                self._accept_column(subject)  # hidden by the privacy rule for few values: the admin's "use" is that review
                build = self._build()
            if found is not None and choice == gm.HIDDEN:
                self._record_closed(found)
            if name.strip() == (found.name if found is not None else ""):
                name = ""  # the Build's own name: nothing typed
            # a hide, a take-back and whatever opens or re-opens a protected column is never left waiting
            if _DRAFTING.get() and found is not None and choice not in (gm.HIDDEN, gm.WITHDRAWN) \
                    and found.kind not in (gm.P_FEW_VALUES, gm.P_PERSONAL, gm.P_NAMES) and found.decision != gm.HIDDEN:
                record = gm.one_decision(build, subject, choice, by=by, name=name, words=words, time_column=time_column)
                return "UI-DRAFT-REPLACED" if kb.add_draft(self.store, [record]) else "saved"
            gm.confirm_one(self.store, build, subject, choice, by=by, name=name, words=words, time_column=time_column,
                           config_service=self._svc)
        except StoreRefusedError as exc:
            self._note_kept(gm.Q_MEASURE, subject)
            return exc.message_id
        except ValueError:
            return "UI-COLUMNS-REFUSED"
        return "saved"

    def _accept_column(self, subject: str) -> None:
        generation = self.store.active_generation()
        snapshot = kb.read_structure(self.store, generation, self.source_id)
        plan, _, column = subject.rpartition(".")
        path = next(src_review.path_of(t, c) for t in snapshot.tables for c in t.columns
                    if c.name == column and am.physical_name(snapshot.dialect, t.schema_name, t.name) == plan)
        with self.store.reader_for(generation) as reader:
            accepted = src_review.accepted(reader.read_items(), self.source_id)
        review = {**accepted, "source_id": self.source_id,
                  "columns": {**(accepted.get("columns") or {}), path: kref.TAG_PUBLIC}}
        opened = am.Confirmation(am.Q_OPENED, subject, str((accepted.get("columns") or {}).get(path, "-")), name=path)
        kb.republish(self.store, generation, add_items=[src_review.review_item(review), kb.confirmation_item(opened)])

    def _record_closed(self, found: Any) -> None:
        """A column is closed (hidden, or its approval taken back): the physical columns are noted, so that every answer made
        before is no longer shown, and their stored values go. A table's names card stands for its name columns."""
        generation = self.store.active_generation()
        table, _, column = found.subject.rpartition(".")
        if found.kind == gm.P_NAMES:
            snapshot = kb.read_structure(self.store, generation, self.source_id)
            columns = [c for t in snapshot.tables if am.physical_name(snapshot.dialect, t.schema_name, t.name) == table
                       for c in gm.name_columns(t.name, t, gm.Settings.read(self._svc))]
        else:
            columns = column.split("*")
        kb.republish(self.store, generation, add_items=[kb.confirmation_item(am.Confirmation(
            am.Q_CLOSED, f"{table}.{c}", secrets.token_hex(8))) for c in columns])
        kb.supersede_draft(self.store, {(gm.Q_MEASURE, f"{table}.{c}") for c in columns})
        value_store.purge_quietly(self.store, [value_store.column_path(value_store.ANY_SOURCE, table, c) for c in columns])

    def close_column(self, subject: str) -> None:
        """Before the admin's choice for a protected column is taken back: its stored values go now and older replies that read
        it are no longer shown; a column hidden for few values also gets back the review tag it had. Else nothing happens."""
        found = next((p for p in gm.list_proposals(self._build()) if p.subject == subject), None)
        generation = self.store.active_generation()
        with self.store.reader_for(generation) as reader:
            items = reader.read_items()
        opened = next((c for c in kb.confirmations_from_items(items)
                       if (c.kind, c.subject) == (am.Q_OPENED, subject) and c.choice != gm.OPENED_CLOSED), None)
        if opened is None and found is not None and found.kind == gm.P_NAMES:
            self._record_closed(found)
            return
        if opened is None and (found is None or found.kind not in (gm.P_PERSONAL, gm.P_FEW_VALUES)):
            return
        add = [kb.confirmation_item(am.Confirmation(am.Q_OPENED, subject, gm.OPENED_CLOSED))]
        if opened is not None:
            accepted = src_review.accepted(items, self.source_id)
            columns = dict(accepted.get("columns") or {})
            if opened.choice == "-":
                columns.pop(opened.name, None)
            else:
                columns[opened.name] = opened.choice
            add.append(src_review.review_item({**accepted, "source_id": self.source_id, "columns": columns}))
        kb.republish(self.store, generation, add_items=add)
        kb.supersede_draft(self.store, {(gm.Q_MEASURE, subject)})
        if found is not None:
            self._record_closed(found)
        table, _, column = subject.rpartition(".")
        value_store.purge_quietly(self.store, [value_store.column_path(value_store.ANY_SOURCE, table, column)])

    @_once_per_view
    def links(self) -> dict[str, Any]:
        """The "How your tables belong together" list: every link with the one state the answer model itself gives it, and the
        places where two certain ways exist. Names, states and shares only; a hidden column name is in no entry."""
        generation = self.store.active_generation()
        out: dict[str, Any] = {"generation": generation or 0, "links": [], "ways": []}
        if generation is None or kb.read_structure(self.store, generation, self.source_id) is None:
            return out
        build = self._build()
        hidden = kb.read_hidden_names(self.store, generation)
        shown = lambda column: "" if not column or src_review.redacted(column, hidden) else column  # noqa: E731
        listed = {state.subject for state in am.listed_links(build.link_states)}
        low = int(self._svc.engine_setting("answer_model", "decide_min_match_percent")) / 100
        draft, draft_ways = self._draft(am.Q_LINK), self._draft(am.Q_WAY)
        for state in build.link_states:
            out["links"].append({
                "reference": km.sha256_hex(state.subject), "state": state.state, "why": state.why,
                "listed": state.subject in listed,
                "weak": state.why in am.WEAK or (state.state == am.L_WAITING and state.share is not None and state.share < low),
                "child": state.child, "child_column": shown(state.child_column), "parent": state.parent,
                "parent_column": shown(state.parent_column), "can_accept": state.can_accept, "clear": state.clear,
                "proven": state.proven, "waiting": state.subject in draft,
                "percent": None if state.share is None else int(state.share * 100)})  # rounded down: never more than measured
        self._free_text_links(build, generation, out["links"])
        endings = wording.words(self._svc)
        one = lambda table: wording.one(gm.spoken(table.split(".")[-1]), *endings)  # noqa: E731
        for row in out["links"]:
            row["child_one"], row["parent_one"] = one(row["child"]), one(row["parent"])
        chosen = {f"{start}>{goal}": key for start, goal, key in build.model.usual_ways}
        chosen.update({subject: c.choice for subject, c in draft_ways.items()})
        for start, goal, paths in mg.usual_way_questions(build.model):
            subject = f"{start}>{goal}"
            out["ways"].append({"subject": subject, "start": start, "goal": goal, "start_one": one(start), "goal_one": one(goal), "chosen": chosen.get(subject, ""),
                                "waiting": subject in draft_ways, "options": [
                {"key": mg.way_key(path), "path": [{"child": k.child_table, "parent": k.parent_table,
                                                    "child_column": "" if k.private else shown(k.child_column)} for k in path]}
                for path in paths]})
        return out

    def _free_text_links(self, build: Any, generation: int, rows: list[dict[str, Any]]) -> None:
        """A link offered only because addresses or other free texts match is no question while a key link between the same
        two tables is in use: it goes to "Unlikely" (weak) and is not part of the recommendation."""
        structure = kb.read_structure(self.store, generation, self.source_id)
        types = {(t.name.casefold(), c.name.casefold()): gm.base_type(c.type_name) for t in structure.tables for c in t.columns}
        code = {str(w).casefold() for w in self._svc.engine_setting("generated_measures", "link_code_words")}
        address = {str(w).casefold() for w in self._svc.engine_setting("generated_measures", "address_words")}

        def free(state: Any) -> bool:
            words = {w.casefold() for w in gm.words_of(state.child_column)}
            kind = types.get((state.child.split(".")[-1].casefold(), state.child_column.casefold()), "")
            return kind in cg.TEXT_TYPES and bool(words & address or not words & code)

        used = {(s.child, s.parent) for s in build.link_states
                if (s.state in (am.L_CONFIRMED, am.L_UNCONFIRMED) or s.clear) and not free(s)}
        for state, row in zip(build.link_states, rows):
            if state.state in (am.L_WAITING, am.L_UNCONFIRMED) and not state.clear and (state.child, state.parent) in used \
                    and state.why != am.W_DECLARED and free(state):
                row["weak"], row["listed"] = True, False

    def _open_tables(self, build: Any) -> list[tuple[str, str]]:
        """(table, mark) of the tables nobody has called complete, a waiting Yes counted."""
        marks = dict(build.marks)
        said = self._draft(am.Q_COMPLETENESS).get("source")
        covered = am.bound_tables(said) if said is not None else {}
        return [(t.name, marks.get(t.name, "")) for t in build.model.tables if t.completeness == "unknown"
                and not (t.name in covered and covered[t.name].split("|")[0] == marks.get(t.name, "").split("|")[0])]

    @_once_per_view
    def completeness(self) -> str:
        """"open": the admin has not said that the database holds all data (a note stands under numbers); "complete"; "" = no data."""
        try:
            build = self._build()
        except ValueError:
            return ""
        return "open" if self._open_tables(build) else "complete"

    @_once_per_view
    def completeness_asked(self) -> dict[str, Any]:
        """{"open": [(table, mark)] the tables the admin is asked about, "said": a Yes was given before}."""
        try:
            build = self._build()
        except ValueError:
            return {"open": [], "said": False}
        return {"open": self._open_tables(build), "said": self._said_complete() is not None}

    def _said_complete(self) -> Any:
        waiting = self._draft(am.Q_COMPLETENESS).get("source")
        if waiting is not None:
            return waiting
        generation = self.store.active_generation()
        found = [c for c in kb.confirmations_from_items(self._items(generation))
                     if c.kind == am.Q_COMPLETENESS and c.subject == "source" and c.choice == "complete_all"]
        return found[-1] if found else None

    @_checked_click
    def set_completeness(self, complete: bool, *, by: str, shown: Sequence[tuple[str, str]] = ()) -> str:
        """`shown`: the (table, mark) pairs the page named. The Yes counts for these as they were shown, and for nothing that
        is new or changed since: "saved", "new:N" (N tables still to look at) or a message id."""
        try:
            words: tuple[str, ...] = ()
            new = 0
            if complete:
                asked = dict(self.completeness_asked()["open"])
                seen = dict(shown)
                before = self._said_complete()
                kept = am.bound_tables(before) if before is not None else {}
                for name, mark in asked.items():
                    if seen.get(name, "").split("|")[0] != mark.split("|")[0]:
                        new += 1
                for name, mark in seen.items():
                    kept[name] = mark
                words = tuple(sorted(f"{name}|{mark}" for name, mark in kept.items()))
                if not words:
                    return "new:{}".format(new) if new else "saved"
            said = [am.Confirmation(am.Q_COMPLETENESS, "source", "complete_all" if complete else "not_confirmed",
                                    words=words, by=by, at="" if complete else _said_at())]
            if complete and _DRAFTING.get():
                if kb.add_draft(self.store, said):
                    return "UI-DRAFT-REPLACED"
            else:
                kb.save_confirmations(self.store, said)
        except StoreRefusedError as exc:
            self._note_kept(am.Q_COMPLETENESS, "source")
            return exc.message_id
        except ValueError:
            return "UI-COLUMNS-REFUSED"
        return "new:{}".format(new) if new else "saved"

    def _current(self, generation: str) -> bool:
        return generation == str(self.store.active_generation())

    @_checked_click
    def choose_link(self, reference: str, choice: str, generation: str) -> str:
        """Yes or No on one link: "saved", "UI-LINKS-CHANGED" (read the page again) or a message id; nothing else stores."""
        if not self._current(generation) or choice not in (am.ACCEPT, am.REJECT):
            return "UI-LINKS-CHANGED"
        state = None
        try:
            state = next((s for s in self._build().link_states if km.sha256_hex(s.subject) == reference), None)
            if state is None or (choice == am.ACCEPT and not state.can_accept):
                return "UI-LINKS-CHANGED"
            said = [am.Confirmation(am.Q_LINK, state.subject, choice, at="" if choice == am.ACCEPT else _said_at())]
            if choice == am.ACCEPT and _DRAFTING.get():
                if kb.add_draft(self.store, said):
                    return "UI-DRAFT-REPLACED"
            else:
                kb.save_confirmations(self.store, said)
        except StoreRefusedError as exc:
            if state is not None:
                self._note_kept(am.Q_LINK, state.subject)
            return exc.message_id
        return "saved"

    @_checked_click
    def choose_way(self, subject: str, choice: str, generation: str) -> str:
        """The usual way between two tables ("" = none, the app asks again): "saved" or why not."""
        if not self._current(generation):
            return "UI-LINKS-CHANGED"
        try:
            found = next((w for w in mg.usual_way_questions(self._build().model) if f"{w[0]}>{w[1]}" == subject), None)
            if found is None or (choice and choice not in {mg.way_key(path) for path in found[2]}):
                return "UI-LINKS-CHANGED"
            said = [am.Confirmation(am.Q_WAY, subject, choice, at="" if choice else _said_at())]
            if choice and _DRAFTING.get():
                if kb.add_draft(self.store, said):
                    return "UI-DRAFT-REPLACED"
            else:
                kb.save_confirmations(self.store, said)
        except StoreRefusedError as exc:
            self._note_kept(am.Q_WAY, subject)
            return exc.message_id
        return "saved"

    def _offered(self, build: Any) -> tuple[list[Any], list[dict[str, Any]], list[tuple[str, str]], str]:
        """(column proposals, link rows, ways as (subject, way key), fingerprint): the ONE list the page's button shows and
        accepts. A link under "Unlikely" (weak) is never in it."""
        columns = [p for p in gm.list_proposals(build) if p.certainty == gm.CLEAR and p.proposal and not p.decision]
        chosen = {km.sha256_hex(s.subject) for s in (*am.recommended_links(build.link_states),
                                                     *am.listed_links(build.link_states))}
        links = [row for row in self.links()["links"] if row["reference"] in chosen and not row["weak"]]
        # the ways as they are once these links are in use: named before the click, never added by it
        waiting = self._draft(am.Q_LINK)
        named = {(s.child, s.child_column, s.parent, s.parent_column) for s in build.link_states
                 if km.sha256_hex(s.subject) in {row["reference"] for row in links} or s.subject in waiting}
        after = dataclasses.replace(build.model, links=tuple(
            dataclasses.replace(k, accepted=True, found=False)
            if (k.child_table, k.child_column, k.parent_table, k.parent_column) in named else k for k in build.model.links))
        chosen_ways = self._draft(am.Q_WAY)
        ways = [way for way in mg.recommended_ways(after) if way[0] not in chosen_ways]
        shown = km.sha256_hex(km.canonical_json([[[p.subject, p.proposal] for p in columns],
                                                 sorted(row["reference"] for row in links), sorted(map(list, ways))]))
        return columns, links, ways, shown

    @_once_per_view
    def recommendation(self) -> dict[str, Any]:
        """Everything the page's one button would confirm, so the page can name it: {"columns": [(table, name, choice,
        column type)], "links": [entries of links()], "ways": [(start, goal)], "shown": the list's fingerprint}. Names only."""
        try:
            build = self._build()
        except ValueError:
            return {"columns": [], "links": [], "ways": [], "shown": ""}
        columns, links, ways, shown = self._offered(build)
        return {"columns": [(p.table, p.name, p.proposal, p.column_type) for p in columns], "links": links,
                "ways": [tuple(subject.split(">", 1)) for subject, _key in ways], "shown": shown}

    @_checked_click
    def accept_all(self, generation: str, shown: str, *, by: str) -> int | str:
        """The page's one button: exactly the list the admin read; anything else since then stores nothing."""
        if not self._current(generation):
            return "UI-LINKS-CHANGED"
        try:
            build = self._build()
            columns, links, ways, now = self._offered(build)
            if shown != now:
                return "UI-LINKS-CHANGED"
            named = {row["reference"] for row in links}
            more = [am.Confirmation(am.Q_LINK, s.subject, am.ACCEPT, by=by)
                    for s in build.link_states if km.sha256_hex(s.subject) in named]
            more += [am.Confirmation(am.Q_WAY, subject, key, by=by) for subject, key in ways]
            figures = gm.clear_decisions(build, by=by) if columns else []
            count = len(figures)
            if figures or more:  # one publish for the whole click
                if _DRAFTING.get():
                    if kb.add_draft(self.store, [*figures, *more]):
                        return "UI-DRAFT-REPLACED"
                else:
                    kb.save_confirmations(self.store, [*figures, *more])
        except StoreRefusedError as exc:
            return exc.message_id
        except ValueError:
            return "UI-COLUMNS-REFUSED"
        return count + len(more)

    def recommended(self, *, by: str) -> int | str:
        """"Use the recommended choices": the clear figures and the clear links in one click; the number confirmed, or a message
        id. Doubtful and personal ones stay as they are."""
        try:
            figures = gm.clear_decisions(self._build(), by=by)
            return len(figures) + am.accept_recommended(self.store, self._build, by=by, also=figures)
        except StoreRefusedError as exc:
            return exc.message_id
        except ValueError:
            return "UI-COLUMNS-REFUSED"

    def accept_binding(self, fingerprint: str, field: str) -> str:
        """A doubtful pack binding, accepted on its own (with the rest of the proposal as far as it is clear)."""
        return confirm_source_review(self._svc, store=self.store, source_id=self.source_id, expected_fingerprint=fingerprint,
                                     also=(field,))

    def confirm(self, fingerprint: str) -> str:
        """THE same call as --confirm-review (`confirm_source_review`), on the app's own store: "confirmed" or a message id."""
        return confirm_source_review(self._svc, store=self.store, source_id=self.source_id, expected_fingerprint=fingerprint)


def configured_sources(parts: Any, data_root: Path, protected_roots: Any) -> Callable[[], list[Any]]:
    """The configured databases as the Build reads them; asked each time, so a changed settings file counts at once."""
    def sources() -> list[Any]:
        config, found = parts.config_service.load(), []
        for entry in config.get("sources.sql_connections") or ():
            try:
                found.append(src.knowledge_source(config, parts.config_service, audit=parts.audit, egress=parts.egress,
                                                  entry=entry, data_root=data_root, protected_roots=protected_roots))
            except src.SourceRefused as exc:  # a file that is gone: the reader of this list names it as not read
                if exc.message_id == src.MSG_SERVER_LOCKED:  # switched off: nothing is read, and never without the server
                    raise
        return found

    return sources


def publish_waiting_first(admin: Any) -> None:
    """Before a Build publishes: the waiting decisions. build_run.RunError when they stay unpublished - never a success."""
    said = admin.publish_changes() if admin is not None else "saved"
    if said != "saved":
        logging.getLogger(__name__).error("draft_not_published id=%s", said)
        raise build_run.RunError("draft_not_published")


def layer_updates(parts: Any, controller: Any, data_root: Path, protected_roots: Any,
                  publish: Callable[[str], None]) -> refresh_wire.LayerUpdates:
    """The daily update of the published layer: the sources and files the Build reads, and the Publish button."""
    sources = configured_sources(parts, data_root, protected_roots)

    def files() -> list[Path]:
        state = controller.state()
        folder = str(state.get("pdf_folder") or "")
        return [Path(folder) / str(name) for name in state.get("pdf_files", [])] if folder else []

    def adapter() -> Any:
        reader = getattr(parts.model_service, "answering_adapter", None)
        return reader() if callable(reader) else None

    return refresh_wire.LayerUpdates(data_root, svc=parts.config_service, store=parts.store, sources=sources,
                                     adapter=adapter, publish=publish, files=files, audit=parts.audit)


def build_source_components(source: kb.KnowledgeSource, *, store: KnowledgeStore, config: EngineConfig,
                            config_service: ConfigService, pack: Mapping[str, Any], egress: EgressGuard,
                            audit: AuditStore, gate: Any, auth: AuthStore) -> tuple[ae.AnswerEngine, Any, AdminKnowledge]:
    """One factory for startup and a source replacement after Build."""
    generation = store.active_generation()
    hidden_names = kb.read_hidden_names(store, generation) if generation is not None else ()
    snapshot = kb.read_structure(store, generation, source.source_id)
    entrypoint = kref.AnswerOrchestrator(store, AuthAcl(auth, gate), config_service=config_service)
    connector = source.connect(list(src.answer_tables(config, snapshot, hidden_names)))
    pack = src.assigned_pack(config_service.load(), config_service, pack)
    kl.attach(store, source.source_id, config_service, pack, workbook=source.workbook,
              hidden=lambda: (*hidden_names, *entrypoint.current_hidden_names()))
    kl.refresh(store)  # another program version or an older generation: the layer is made before the first question
    engine = af.build_engine(config_service=config_service, pack=pack, source_id=source.source_id, store=store,
                             confirm_groups=bool(config_service.engine_setting("generated_measures", "confirm_groups")),
                             connector=connector, egress=egress, audit=audit, gate=gate, entrypoint=entrypoint,
                             hidden_names=hidden_names,
                             hidden_names_reader=lambda generation_id: (*kb.read_hidden_names(store, generation_id),
                                                                        *entrypoint.current_hidden_names()))
    admin = AdminKnowledge(store, source.source_id, config_service, gate=gate, model_provider=engine._catalogue_for, pack=pack)
    return engine, entrypoint, admin


class AppStatus:
    """The status page: engine and answer service state, and per source the last reading time of the active generation."""

    def __init__(self, store: KnowledgeStore, source: kb.KnowledgeSource | None, text: Callable[..., str],
                 model: Callable[[], tuple[str, str, bool]] | None = None) -> None:
        self._store, self._source, self._text = store, source, text
        self._model = model

    def _model_text(self) -> str:
        """The true state of the model now (never a fixed "connected")."""
        state, name, switched_on = self._model() if self._model is not None else ("", "", False)
        # the model service's own state ids
        key = {"ready": "UI-MODEL-AI-READY" if switched_on else "UI-MODEL-AI-OFF", "starting": "UI-MODEL-AI-STARTING",
               "failed": "UI-MODEL-AI-FAILED"}.get(state, "UI-MODEL-AI-NOT-CHOSEN")
        return self._text(key, model=name or self._text("UI-ADMIN-MODEL-COMPANY"))

    def set_source(self, source: kb.KnowledgeSource | None) -> None:
        self._source = source

    def get_status(self, principal_id: str) -> dict[str, Any]:
        generation = self._store.active_generation()
        read_times: dict[str, str] = {}
        if generation is not None and (self._store.gen_dir(generation) / kb.READ_TIMES_FILE).exists():
            with self._store.reader_for(generation) as reader:
                read_times = dict(json.loads(reader.read_file(kb.READ_TIMES_FILE).decode("utf-8")))
        unknown = self._text("UI-UNKNOWN")
        sources = []
        if self._source is not None:
            sid = self._source.source_id
            sources.append({"source": sid, "health": self._text("UI-ENGINE-READY") if sid in read_times else unknown,
                            "last_reading_time": read_times.get(sid, unknown)})
        return {"engine": self._text("UI-ENGINE-READY") if generation is not None else unknown,
                "model": self._model_text(), "sources": sources}


class WebServer:
    """The FastAPI server of autorag/ui/server.py behind the `Server` protocol; imported only when used."""

    def __init__(self, parts: AppParts) -> None:
        from autorag.ui import server as web  # late import: app_main itself needs no web framework

        self._web, self._parts = web, parts
        status = AppStatus(parts.store, parts.source,
                           lambda key, **values: web._text(parts.config_service, key, **values),  # noqa: SLF001
                           parts.answers.model_state)
        from autorag.ui.sources_pages import SourcesController

        def source_ready(source: kb.KnowledgeSource, generation: int | None = None, settings: Any = None) -> None:
            settings = settings or parts.config_service  # a published layer is read with its own view of the settings
            engine, entrypoint, admin = build_source_components(
                source, store=parts.store, config=settings.load(), config_service=settings,
                pack=parts.pack or {}, egress=parts.egress, audit=parts.audit, gate=parts.gate, auth=parts.auth)
            parts.answers.replace_engine(engine, entrypoint, source, generation)
            parts.entrypoint, parts.source = entrypoint, source
            parts.admin = admin
            if publish_state is not None:
                publish_state.reopen("UI-PUBLISH-STEP-2")
            if hasattr(self, "app"):
                self.app.state.admin_context.knowledge = parts.admin
                self.app.state.status_provider.set_source(source)
            if parts.update_service is not None:  # a layer changes by a new Build and Publish, not by the daily reading
                parts.update_service.built_layer = settings is not parts.config_service
                parts.update_service.set_source(source if settings is parts.config_service else None)

        def source_unavailable() -> None:
            parts.answers.disconnect("UI-SOURCE-NOT-CONNECTED")
            parts.entrypoint, parts.source, parts.admin = None, None, None
            if publish_state is not None:
                publish_state.reopen("UI-PUBLISH-STEP-2")
            status.set_source(None)
            if hasattr(self, "app"):
                self.app.state.admin_context.knowledge = None
            if parts.update_service is not None:
                parts.update_service.built_layer = False
                parts.update_service.set_source(None)

        data_root = parts.data_root or parts.store.root.parent
        protected_roots = (
            data_root,
            _under(data_root, parts.config.get("logging.folder")),
            _under(data_root, parts.config.get("knowledge.store_folder")),
            _under(data_root, parts.config_service.engine_setting(_APP, "auth_file")).parent,
        )
        source_controller = SourcesController(parts.config_service, egress=parts.egress, audit=parts.audit,
                                              store=parts.store, pack=parts.pack, on_published=source_ready,
                                              on_unavailable=source_unavailable, auth_store=parts.auth,
                                              data_root=data_root, protected_roots=protected_roots)
        source_controller.model_service = parts.model_service
        self._source_controller = source_controller
        from autorag.engine.publish_state import PublishState

        active_users = any(active for _principal, active, _roles in parts.auth.policy_snapshot()[1])
        publish_name = Path(str(parts.config_service.engine_setting("app_main", "publish_state_file")))
        if publish_name.name != str(publish_name) or publish_name.is_absolute():
            raise ValueError("publish_state_file_must_be_local_name")
        publish_path = data_root / publish_name
        publish_state = PublishState(publish_path, initial_open=active_users and parts.store.active_generation() is not None)

        def publish_readiness() -> dict[str, bool]:
            model_state = parts.model_service.state()[0] if parts.model_service is not None else ""
            generation = parts.store.active_generation()
            source_id = str(getattr(parts.source, "source_id", ""))
            update = parts.update_service.snapshot() if parts.update_service is not None else {}
            successful_update = any(getattr(run, "source_id", "") == source_id and getattr(run, "result", "") == "ok"
                                    for run in update.get("runs", ())) if source_id else False
            # figures of a published Build are read by that Build: there is no daily reading to wait for
            successful_update = successful_update or bool(getattr(parts.update_service, "built_layer", False))
            users = parts.auth.policy_snapshot()[1]
            resources = parts.admin.resources() if parts.admin is not None else []
            paths = [path for path, _label in resources]
            user_has_right = bool(resources) and any(active and parts.admin.may_see_any(principal, paths)
                                                     for principal, active, _roles in users)
            return {"ai_tested": model_state == "ready", "data_built_read": generation is not None and parts.answers.connected,
                    "step_4a": publish_state.step_passed("step_4a"), "update_succeeded": successful_update,
                    "user_with_rights": user_has_right}

        self.app = web.create_app(parts.config_service, parts.auth, parts.auth.codec, parts.answers, status,
                                  bootstrap=parts.bootstrap if parts.first_run else None, admin=parts.admin,
                                   sources=source_controller, update_service=parts.update_service,
                                  model_service=parts.model_service, publish_state=publish_state,
                                  publish_readiness=publish_readiness)
        review = getattr(self.app.state, "build_review", None)
        from autorag.engine import report_rules
        from autorag.ui.rule_pages_pages import Words

        words = Words(parts.config_service)
        rules = report_rules.ReportRules(parts.config_service, data_root, engine=lambda: parts.answers._engine,  # noqa: SLF001
                                         say=words, private=review,
                                         knowledge=lambda: self.app.state.admin_context.knowledge)
        rules.store = parts.store
        self.app.state.rule_pages = rules
        parts.answers.use_live(live_switch.LiveSwitch(  # the admin's one switch: figures from the source or the layer
            data_root, svc=parts.config_service, store=parts.store,
            sources=configured_sources(parts, data_root, protected_roots)))
        parts.answers.report_rule = lambda question, principal, engine: report_rules.answer(
            question, principal, engine, parts.store, words) if parts.config_service.engine_setting(
            "report_rules", "enabled") is True else None
        if review is not None:
            def publish(principal: str) -> None:
                publish_waiting_first(parts.admin)  # what waits goes into the layer that is published again
                source, settings = layer_publish.publish_run(
                    data_root, svc=parts.config_service, store=parts.store,
                    egress=parts.egress, actor=principal, audit=parts.audit,
                    extra=rules.extras(principal))
                source_ready(source, settings=settings)

            review.publisher = rules.publisher = publish
            if parts.update_service is not None:
                parts.update_service.before_run = lambda: parts.admin.publish_changes() if parts.admin is not None else None
            if parts.update_service is not None:
                parts.update_service.layer = layer_updates(parts, source_controller, data_root, protected_roots,
                                                           publish)
            review.served = lambda: str((layer_publish.served_record(parts.store) or {}).get("map", ""))
        # Bound here, exclusively, and known to the network guard: the watchdog accepts what this server accepts.
        self._listener = parts.egress.open_web_listener(parts.port)

    def serve(self) -> None:
        self._web.serve(self.app, self._parts.port, self._parts.host, listener=self._listener)

    def shutdown(self) -> None:
        if self._parts.update_service is not None:
            self._parts.update_service.stop()
        if self._parts.model_service is not None:
            self._parts.model_service.stop()
        self._listener.close()  # uvicorn stops on Ctrl+C and returns from serve()
        wait_seconds = float(self._parts.config_service.engine_setting("app_main", "build_shutdown_wait_seconds"))
        self._source_controller.stop_and_wait(wait_seconds)
        self._parts.answers.close_engines()


def web_server_factory(parts: AppParts) -> Server:
    return WebServer(parts)


def load_pack(cfg: EngineConfig) -> tuple[Mapping[str, Any], Path | None]:
    """The active domain pack (`knowledge.active_domain_pack` in `knowledge.domain_packs_folder`); none or invalid = an empty pack
    (no measure, so every number is refused)."""
    name = str(cfg.get("knowledge.active_domain_pack") or "")
    if not name:
        return {}, None
    folder = Path(str(cfg.get("knowledge.domain_packs_folder"))) / name
    check = pack_validator.validate_pack(folder)
    if not check.valid:
        _LOG.error("pack_invalid pack=%s", check.pack_id or name)
        return {}, None
    manifest = yaml.safe_load((folder / "manifest.yaml").read_text(encoding="utf-8"))
    pack = dict(yaml.safe_load((folder / str(manifest["files"]["definitions"])).read_text(encoding="utf-8")) or {})
    pack.setdefault("pack", {"id": check.pack_id, "version": check.version})
    return pack, folder


class SettingsFileError(RuntimeError):
    """The admin's settings file can not be used; `text` is the catalogue text (file, line or key; never a value)."""

    def __init__(self, message_id: str, text: str) -> None:
        super().__init__(text)
        self.message_id, self.text = message_id, text


def proposal_text(svc: ConfigService, key: str, **values: Any) -> str:
    """A catalogue text: the settings catalogue first, then the UI proposal file (autorag/ui/strings.proposal.yaml)."""
    try:
        return str(svc.get_message(key, **values))
    except Exception:
        pass
    catalogue = yaml.safe_load((Path(__file__).parent / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8")) or {}
    return str(catalogue.get(key, key)).format(**values)


def settings_path(override: Path | str | None, svc: ConfigService) -> Path:
    """The admin's settings file: the start option, else <app folder>\\<app_main.settings_file>; resolved ONCE to an absolute path
    (a relative one counts from the start folder) and checked as local BEFORE any access. Only this path is handed on; a network
    share, mapped network drive or device path stops the start."""
    raw = str(Path(override) if override else app_root(svc) / str(svc.engine_setting(_APP, "settings_file")))
    try:
        check_lexical_path(raw, allow_lan=False, svc=svc)  # no file access
        path = Path(os.path.abspath(raw))  # no file access either
        # base: only the app's own folder (the path is absolute); the drive type is checked before the path is touched
        validate_path(str(path), base=Path(__file__).parent, allow_lan=False, svc=svc)
    except PathRejectedError:
        raise SettingsFileError("UI-SETTINGS-FILE-NOT-LOCAL", proposal_text(svc, "UI-SETTINGS-FILE-NOT-LOCAL", path=raw)) from None
    return path


def _one_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def write_default_settings(svc: ConfigService, path: Path) -> None:
    """The settings file of a first start (the config service writes it), with the app's own explanation texts."""
    svc.write_first_settings(path, lambda key, **values: proposal_text(svc, key, **values))


def settings_service(path: Path) -> ConfigService:
    """THE settings service of the app: the admin's file at `path` (created from the defaults when missing). A file that is not
    readable YAML stops with its line; a value the schema refuses (also a secret typed into the file) stops with its key. Never
    a silent fall back to the defaults."""
    base = ConfigService()
    if not path.exists():
        write_default_settings(base, path)
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = mark.line + 1 if mark is not None else 1
        raise SettingsFileError("UI-SETTINGS-FILE-BROKEN", proposal_text(
            base, "UI-SETTINGS-FILE-BROKEN", path=path, line=line, problem=_one_line(getattr(exc, "problem", "")))) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsFileError("UI-SETTINGS-FILE-BROKEN", proposal_text(
            base, "UI-SETTINGS-FILE-BROKEN", path=path, line=1, problem=type(exc).__name__)) from None
    if not isinstance(loaded, dict):
        raise SettingsFileError("UI-SETTINGS-FILE-BROKEN", proposal_text(
            base, "UI-SETTINGS-FILE-BROKEN", path=path, line=1, problem=type(loaded).__name__))
    svc = ConfigService.for_settings_file(path)
    try:
        svc.load()
    except Exception as exc:  # ConfigError names the key; pydantic errors are cut to their first line (no value is echoed)
        raise SettingsFileError("UI-SETTINGS-FILE-INVALID", proposal_text(
            base, "UI-SETTINGS-FILE-INVALID", path=path, detail=_one_line(str(exc).splitlines()[0] if str(exc) else type(exc).__name__))) from None
    return svc


def start_options(argv: Sequence[str]) -> Any:
    """python -m autorag.app_main [--settings <file>] [--confirm-review]; no secret is ever a start option."""
    import argparse

    parser = argparse.ArgumentParser(prog="autorag.app_main")
    parser.add_argument("--settings", type=Path, default=None)
    parser.add_argument("--confirm-review", action="store_true")
    return parser.parse_args(list(argv))


def _codec(vault: Any, cfg: EngineConfig, svc: ConfigService) -> SessionTokenCodec:
    slot = str(svc.engine_setting(_SEC, "session_key_slot"))
    raw = vault.get(slot)
    if not raw:
        raw = generate_signing_key(svc).hex()
        vault.set(slot, raw)
    return SessionTokenCodec(bytes.fromhex(raw), cfg, config_service=svc)


def app_root(svc: ConfigService) -> Path:
    """%<discovery_report.default_base_env>%\\<app_main.app_folder> (the user's own app data folder; no admin rights needed)."""
    base = os.environ.get(str(svc.engine_setting("discovery_report", "default_base_env")))
    return (Path(base) if base else Path.home()) / str(svc.engine_setting(_APP, "app_folder"))


def _under(root: Path, value: Any) -> Path:
    path = Path(str(value))
    return path if path.is_absolute() else root / path


def confirm_source_review(config_service: ConfigService | None = None, *, data_dir: Path | None = None,
                          expected_fingerprint: str | None = None, store: KnowledgeStore | None = None,
                          source_id: str | None = None, also: Sequence[str] = ()) -> str:
    """THE documented admin call for WO-APP5 point 2: accept the build's proposal (one review per source) for the configured source
    of this app, in the app's own store. Takes effect without a build (new generation) and survives every rebuild.
    Returns "confirmed" or a message id: MSG-SEC-13 when the knowledge changed meanwhile (read again and repeat; nothing is lost),
    `source_review.MSG_NO_REVIEW` when there is no proposal. A server route must call this same function."""
    svc = config_service or ConfigService()
    cfg = svc.load()
    if store is None:  # the command line: the app's store from the settings; the admin page passes the running app's store
        root = Path(data_dir) if data_dir is not None else app_root(svc)
        settings = dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(_under(root, cfg.get("knowledge.store_folder"))))
        store = KnowledgeStore(settings)
    if source_id is None:
        entry = src.configured_entry(cfg, svc)
        if entry is None:
            return src_review.MSG_NO_REVIEW
        source_id = src.source_id_of(entry)
    try:  # sr.confirm republishes under the store's commit lock (expected generation checked there)
        src_review.confirm(store, source_id, expected_fingerprint=expected_fingerprint, also=also)
    except src_review.ReviewMissing:
        return src_review.MSG_NO_REVIEW
    except StoreRefusedError as exc:
        return exc.message_id
    return "confirmed"


def start_advance_reading(answers: Answers, auth: Any, store: Any, svc: ConfigService) -> Callable[[], None]:
    """In the background: after the start, after every Build and after a change of rights the model reads the lists in
    advance. The background learning looks here before each of its calls, so it never keeps the reading out.
    Returns the stop call."""
    stop, turn = threading.Event(), threading.Lock()
    done: set[str] = set()
    finished: tuple[Any, ...] | None = None
    started = 0

    def look() -> None:
        nonlocal finished, started
        with turn:
            if stop.is_set():
                return
            try:
                if answers.server_starts() != started:  # restarted: what was read in before is gone
                    started = answers.server_starts()
                    done.clear()
                    answers.forget_read()
                    finished = None
                state = (store.active_generation(), auth.acl_epoch(), *answers.model_state(), answers.waiting())
                if state != finished:
                    finished = state if answers.warm_readings(auth.one_user_per_role_set(), done) else None
            except Exception as exc:  # never stops the app
                _LOG.warning("advance_reading_failed error_type=%s", type(exc).__name__)

    def loop() -> None:
        while not stop.wait(float(svc.engine_setting("answer", "stable_beginning_check_seconds"))):
            look()

    thread = threading.Thread(target=loop, name="advance-reading", daemon=True)
    answers.before_learning(look)
    thread.start()

    def close() -> None:
        stop.set()
        answers.close_reading()
        thread.join(timeout=2 * float(svc.engine_setting("answer", "stable_beginning_stop_seconds")))

    return close


def run(server_factory: ServerFactory, *, config_service: ConfigService | None = None, config: EngineConfig | None = None,
        data_dir: Path | None = None, vault: Any | None = None, pack_loader: Callable[[EngineConfig], tuple[Mapping[str, Any], Path | None]]
        = load_pack, watchdog: bool = True, on_step: Callable[[str], None] | None = None,
        settings_file: Path | str | None = None) -> int:
    """Start, serve until the server stops, stop cleanly. 0 = stopped normally, 1 = a start step failed (message id logged).
    Without `config_service` the settings are the admin's file (`settings_path`, created on the first start); a broken file stops
    the start with its line or key (`settings_file_refused`), never with the defaults."""
    step_done = on_step or (lambda _name: None)
    if config_service is None:
        try:
            svc = settings_service(settings_path(settings_file, ConfigService()))
        except SettingsFileError as exc:
            _LOG.error("settings_file_refused message_id=%s text=%s", exc.message_id, exc.text)
            return 1
    else:
        svc = config_service
    with contextlib.ExitStack() as stack:
        step = STEPS[0]
        try:
            cfg = config or svc.load()  # file read only: the guard needs the settings to know what is allowed
            root = Path(data_dir) if data_dir is not None else app_root(svc)
            logs = _under(root, cfg.get("logging.folder"))
            logs.mkdir(parents=True, exist_ok=True)
            egress = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=logs / str(svc.engine_setting(_APP, "audit_file")),
                                             last_block_path=logs / str(svc.engine_setting(_APP, "egress_block_file")))
            stack.enter_context(egress.socket_guard.intercept_sockets())
            if watchdog:
                egress.start_watchdog()
                stack.callback(egress.stop_watchdog)
            step_done(step)
            step = STEPS[1]
            host, port = str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))
            if host != str(svc.safety_floor("network.engine_host")):  # OWN-15: 127.0.0.1 only, no LAN hosting
                raise PermissionError("network.engine_host")
            step_done(step)
            step = STEPS[2]
            audit = AuditStore(logs / str(svc.engine_setting(_APP, "audit_file")))  # the file the egress guard writes too
            step_done(step)
            step = STEPS[3]
            keys = vault if vault is not None else KeyringVault(str(svc.engine_setting(_SEC, "keyring_service")))
            private_codes.use_vault(keys)  # the key of the one-way codes of private columns lives in the same store
            auth = AuthStore(root / str(svc.engine_setting(_APP, "auth_file")), cfg, config_service=svc, codec=_codec(keys, cfg, svc), audit_store=audit,
                             ledger_vault=keys)
            settings = dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(_under(root, cfg.get("knowledge.store_folder"))))
            store = KnowledgeStore(settings)
            auth.deny_listener = lambda resources: value_store.purge_quietly(store, [value_store.resource_path(r) for r in resources])
            source_recovery_ready = kb.recover_interrupted_build(store)
            step_done(step)
            step = STEPS[4]
            pack, _pack_dir = pack_loader(cfg)
            source, refusal = None, None
            try:
                source = src.knowledge_source(
                    cfg, svc, audit=audit, egress=egress, data_root=root,
                    protected_roots=(logs, _under(root, cfg.get("knowledge.store_folder")),
                                     _under(root, svc.engine_setting(_APP, "auth_file")).parent),
                )
            except src.SourceRefused as exc:
                refusal = exc.message_id
                _LOG.warning("source_refused message_id=%s", exc.message_id)
            if source is not None and not source_recovery_ready:
                source = None  # the admin Build action must replace a partial first generation
                refusal = "UI-SOURCE-NOT-CONNECTED"
            if source is not None and store.active_generation() is None and kb.local_storage_consent_recorded(store):
                # A prior explicit Yes permits the unattended first Build; otherwise the admin page asks first.
                try:
                    kb.build_knowledge(source, store=store, config_service=svc, config=cfg, audit_store=audit,
                                       pack=src.assigned_pack(cfg, svc, pack) or None)
                except kb.BuildFailed as exc:
                    _LOG.error("build_failed step=%s error_type=%s", exc.step, exc.error_type)
            step_done(step)
            step = STEPS[5]
            gate = af.make_gate(svc, AuthPolicySource(auth))
            step_done(step)
            step = STEPS[6]
            engine = None
            entrypoint = None
            admin = None
            # what the admin published from the new Build is what the chat reads, from the start on
            layer = layer_publish.published(store, svc, audit, egress) if source_recovery_ready else None
            settings = svc
            if layer is not None:
                source, settings = layer
                refusal = None
            if source is not None:
                engine, entrypoint, admin = build_source_components(
                    source, store=store, config=settings.load(), config_service=settings, pack=pack, egress=egress,
                    audit=audit, gate=gate, auth=auth)
            step_done(step)
            step = STEPS[7]
            bootstrap = BootstrapManager(auth, root / str(svc.engine_setting(_APP, "first_admin_token_file")), cfg, config_service=svc)
            first_run = bootstrap.required()
            if first_run:
                bootstrap.issue()  # owner-only file; the first-run page asks for it. Never logged.
                _LOG.warning("first_run message_id=MSG-ACC-05")
            from autorag.engine import pdf_library

            answers = Answers(engine, refusal, gate, entrypoint=entrypoint if source is not None else None,
                              max_records=int(svc.engine_setting(_APP, "release_records_max")),
                              config_service=svc, documents_index_path=pdf_library.pdf_index_path(root, svc),
                              pdf_selection=lambda: pdf_library.pdf_selection(Path(store.root), svc),
                              pdf_changed=lambda: pdf_updater.request(), store=store, source=source)
            update_service = create_update_service(store=store, source=None if layer is not None else source,
                                                   pack=pack or None, config_service=svc, audit=audit)
            update_service.built_layer = layer is not None
            model_service = AppModelService(config_service=svc, egress_guard=egress, audit_store=audit,
                                            vault=keys, data_dir=root)
            answers.attach_ai(AiRunner(model_service, svc))  # ai-wire: never waits for the model; no model = calculated path
            # person9: the same model looks at the columns the rules leave open (engine/column_model)
            column_model.set_provider(model_service.answering_adapter,
                                      _under(root, svc.engine_setting("generated_measures", "person_model_memory_file")))
            stack.callback(column_model.set_provider, None)
            stack.callback(answers.close_engines)
            from autorag.engine.pdf_library import PdfDailyUpdater

            pdf_updater = PdfDailyUpdater(store=store, config_service=svc, data_root=root)
            if update_service is not None:
                update_service.also = pdf_updater
            stack.callback(pdf_updater.stop)
            pdf_updater.start()
            stack.callback(start_advance_reading(answers, auth, store, svc))
            parts = AppParts(cfg, svc, egress, audit, auth, store, answers, bootstrap, first_run, host, port, source, admin,
                             pack, gate, entrypoint, root, update_service, model_service)
            server = server_factory(parts)
            stack.callback(server.shutdown)
            if update_service is not None:
                stack.callback(update_service.stop)
                update_service.start()
            stack.callback(model_service.stop)
            model_service.start()
            step_done(step)
        except Exception as exc:
            _LOG.error("start_failed step=%s error_type=%s", step, type(exc).__name__)
            if getattr(exc, "funcname", "") == "CredWrite":  # Windows refused to store a password: plain words, no detail
                _LOG.error("%s", get_message("UI-VAULT-START-FAILED"))
            if isinstance(exc, WatchdogFailureError):
                _LOG.error("%s", exc)  # the network lock's own halt message (no data in it)
            return 1
        try:
            server.serve()
        except KeyboardInterrupt:
            pass
    return 0


def main(argv: Sequence[str]) -> int:
    """python -m autorag.app_main [--settings <file>] [--confirm-review]; no secret on the command line (settings file only)."""
    options = start_options(argv)
    if options.confirm_review:  # the admin accepts the build's proposal for the configured source (WO-APP5 point 2)
        try:
            svc = settings_service(settings_path(options.settings, ConfigService()))
        except SettingsFileError as exc:
            _LOG.error("settings_file_refused message_id=%s text=%s", exc.message_id, exc.text)
            return 1
        _LOG.info("confirm_review result=%s", confirm_source_review(svc))
        return 0
    return run(web_server_factory, settings_file=options.settings)


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main(sys.argv[1:]))
