"""PM order ai-wire: the connection between the app and the AI loop (`answer_loop.AnswerLoop`).

Only connection lives here; the loop rules, the prompts and the fixed (calculated) path are unchanged.
- W1: one switch `ai.answers_questions` (topic AI model, default Off until the PM turns it on after the release tests, onecore O5). The loop leads only when the switch is On AND the model service
  has a tested adapter ready. Otherwise, and whenever the loop ends without a safe answer, `try_answer` returns None plus the reason
  and the engine's calculated path answers exactly as before (with one note saying the AI was not used and why).
- W2: this module never releases anything itself: it hands the loop's answer back to `AnswerEngine.answer`, which runs it through the
  same exits as every other answer (hidden names, latest guard, ask back, audit record) and then `app_main.Answers` (release record).
- W3: the thinking settings are read FRESH at the start of each question (`ThinkingSettings.read`), with the names of branch
  app-settings (`ai.thinking`, `ai.highest_level`, `ai.users_may_change`); the admin's choice is read from the same options file.
- W4: one question at a time per model; the others wait in order up to `ai.waiting_limit`, at most `ai.wait_seconds`; a cancel
  (leaving the page, signing out, "Answer without AI") stops the work of that user.
No operating value stands in this file: settings are in ui/settings.proposal.yaml (section `ai`), texts in ui/strings.proposal.yaml.
"""

from __future__ import annotations

import collections
import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml

from autorag.engine import answer_loop as al
from autorag.engine.ai_reasons import (  # noqa: F401 - the reason ids, shared with answer_engine
    THOUGHTS_LEFT_OUT, THOUGHTS_NOT_CHECKED, WHY_BUILD, WHY_BUSY, WHY_FAILED, WHY_NO_MODEL, WHY_NO_SAFE, WHY_OFF, WHY_WITHOUT)
from autorag.engine.build_model_lease import LEASE
from autorag.engine.config import SETTINGS_LOCK
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.model_adapter import CancelToken
from autorag.tools.config_loader import own_copy, shared_yaml

_SETTINGS_FILE = Path(__file__).resolve().parent.parent / "ui" / "settings.proposal.yaml"
_SECTION = "ai"
_OPTIONS_SUFFIX_KEY = "options_file_suffix"
# W3 / OWN-26: the model always thinks. Which effort each level (Fast/Automatic/Deep) sends is a setting (`ai.effort_<level>`);
# no offered value switches thinking off. This id means "send nothing: the model server's own default" (technical constant).
_MODEL_DEFAULT = "model_default"


class AiStopped(Exception):
    """The user left the page or signed out while the AI worked: nothing of this question is shown or kept."""


def _proposal() -> dict[str, Any]:
    loaded = shared_yaml(_SETTINGS_FILE) or {}  # parsed once per content: every page and question asks; read only
    return loaded if isinstance(loaded, dict) else {}


_LOG = logging.getLogger(__name__)

def setting(service: Any, key: str) -> Any:
    """`ai.<key>`: the engine settings first, else the default of ui/settings.proposal.yaml (read fresh every time). A value of
    another kind than the declared default (a settings object that does not know the key) gives the default."""
    entry = _proposal()[_SECTION][key]
    default = own_copy(entry["default"] if isinstance(entry, dict) else entry)
    try:
        value = service.engine_setting(_SECTION, key)
    except Exception:  # noqa: BLE001 - not in the engine settings: the declared default
        return default
    return value if _ok(_spec(key), value) or (isinstance(default, str) and isinstance(value, str)) else default


def setting_entry(key: str) -> dict[str, Any]:
    """The declared entry of `ai.<key>` (default, recommended, range), for the page that edits it."""
    return own_copy(_spec(key))


def _spec(key: str) -> dict[str, Any]:
    entry = _proposal()[_SECTION][key]
    return entry if isinstance(entry, dict) else {"default": entry}


def _ok(spec: dict[str, Any], value: Any) -> bool:
    allowed = spec.get("range")
    default = spec.get("default")
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and \
            (not isinstance(allowed, list) or allowed[0] <= value <= allowed[-1])
    return isinstance(allowed, list) and value in allowed


def admin_choice(service: Any, key: str) -> Any:
    """The admin's value of `ai.<key>` from the options file next to the settings file (the file branch app-settings writes:
    `<settings file name><suffix>`, keys written as `ai.<key>`), else the default. A damaged file or a value outside the offered
    ones gives the default (fail safe: users may change nothing). Read at every call, never kept."""
    value = stored_choice(service, key)
    return setting(service, key) if value is None else value


def _options_path(service: Any) -> Path | None:
    reader = getattr(service, "settings_file", None)  # the service's read-only accessor (only config.py writes it)
    path = reader() if callable(reader) else None
    if path is None:
        return None
    return Path(path).with_name(Path(path).name + str(setting(service, _OPTIONS_SUFFIX_KEY)))


def _options(side: Path) -> dict[str, Any]:
    try:
        stored = shared_yaml(side) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    return stored if isinstance(stored, dict) else {}


def stored_choice(service: Any, key: str) -> Any:
    """What the admin saved for `ai.<key>`, or None when nothing (or nothing offered) is saved."""
    side = _options_path(service)
    value = None if side is None else _options(side).get(f"{_SECTION}.{key}")
    return value if value is not None and _ok(_spec(key), value) else None


def save_choices(service: Any, choices: dict[str, Any]) -> bool:
    """The AI page's Save: all values or none. False when a value is not offered or nothing can be written."""
    side = _options_path(service)
    if side is None or not all(_ok(_spec(key), value) for key, value in choices.items()):
        return False
    with SETTINGS_LOCK:  # the lock the answer release step holds
        stored = own_copy(_options(side))
        stored.update({f"{_SECTION}.{key}": value for key, value in choices.items()})
        temporary = side.with_name(side.name + ".new")
        try:
            temporary.write_text(yaml.safe_dump(stored), encoding="utf-8")
            os.replace(temporary, side)
        except OSError:
            return False
    return True


def effort(service: Any, level: str) -> str | None:
    """The thinking effort the model is asked for at this level, read fresh; None = the model server's default."""
    value = str(admin_choice(service, f"effort_{level}"))
    return None if value == _MODEL_DEFAULT else value


@dataclass(frozen=True)
class ThinkingSettings:
    policy: al.ThinkingPolicy
    may_choose: bool

    @classmethod
    def read(cls, service: Any) -> "ThinkingSettings":
        """W3: read FRESH at the start of each question (no copy kept between questions)."""
        level, highest = str(admin_choice(service, "thinking")), str(admin_choice(service, "highest_level"))
        may = bool(admin_choice(service, "users_may_change"))
        show = bool(admin_choice(service, "show_thoughts"))
        return cls(al.ThinkingPolicy(level, highest, users_may_choose=may, show_thoughts=show), may)


@dataclass(frozen=True)
class AiOutcome:
    """What the loop gave: its answer (not yet through the engine's exits), the thoughts for the asking user's fold-out, and
    whether thoughts were left out by the hidden-name check."""
    result: al.LoopResult
    thoughts: str
    thoughts_left_out: bool
    level: str
    model: str = ""  # the name of the model that led ("How I got this")


class _CancelProxy:
    """The adapter with this question's cancel token on every call (leaving the page / sign-out stop the model call)."""

    def __init__(self, adapter: Any, token: CancelToken) -> None:
        self._adapter, self._token = adapter, token

    def complete_json(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("cancel", self._token)
        return self._adapter.complete_json(*args, **kwargs)


class AiRunner:
    """One per app. `model_service.get_adapter()` and `snapshot()["state"]` say whether a tested model is ready (app_model)."""

    def __init__(self, model_service: Any, service: Any, *, clock: Callable[[], float] = time.monotonic,
                 loop_model_factory: Callable[[Any, str | None], Any] | None = None,
                 loop_factory: Callable[..., al.AnswerLoop] | None = None) -> None:
        self._models, self._service, self._clock = model_service, service, clock
        self._loop_model = loop_model_factory or (lambda adapter, reasoning: al.AdapterLoopModel(adapter, reasoning=reasoning))
        self._loop_factory = loop_factory or al.AnswerLoop
        self._turn = threading.Condition()
        self._line: collections.deque[object] = collections.deque()  # tickets in arrival order; the first one runs
        self._tokens: dict[str, set[CancelToken]] = {}
        self._wording: dict[str, set[CancelToken]] = {}  # the tokens of result texts still being written
        self._why_stopped: dict[int, str] = {}
        self._pending: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {}  # the loop's own question back, per conversation
        self._pending_lock = threading.Lock()
        self._places: collections.OrderedDict[str, int] = collections.OrderedDict()  # beginning read ahead -> server slot
        self._closing = False  # the app is closing: nothing more is read in advance
        # the advance reading of a list: a question that starts with the same text waits for it, any other stops it
        self._warm: CancelToken | None = None
        self._warm_text = ""
        self._warm_ticket: object | None = None
        self._learning: CancelToken | None = None  # the background learning's running call, stopped by a question too
        self.gave_way = 0  # how often a question stopped it: the learning asks that table again later
        self._used_at: float | None = None  # the last time somebody did something in the app
        self._at_once = False  # "Learn now": looking at pages does not stop the learning
        self._last_model_metrics: dict[str, Any] = {}
        self._read: set[str] = set()  # the marks of the texts read to the end
        self.before_learning: Callable[[], None] | None = None  # set by the app: a list still to be read in advance goes first

    # ---- state ----------------------------------------------------------------------------------------------------------

    def enabled(self) -> bool:
        return bool(admin_choice(self._service, "answers_questions"))

    def ready_adapter(self) -> Any:
        """The tested adapter, or None while a Build holds the model or it is missing, starting for the first time or failed
        (never waits for it)."""
        return None if LEASE.held_by_build else self._tested_adapter()

    def _tested_adapter(self) -> Any:
        if self._models is None:
            return None
        reader = getattr(self._models, "answering_adapter", None)
        try:
            return reader() if callable(reader) else self._models.get_adapter()
        except EgressBlockedError:
            raise
        except Exception:
            return None

    def thinking(self) -> ThinkingSettings:
        return ThinkingSettings.read(self._service)

    def preselected_level(self) -> str:
        """The level the chat shows as chosen: what the admin set for the way that answers."""
        if str(self._service.engine_setting("answer", "question_plan_ai")) != "plan":
            return ThinkingSettings.read(self._service).policy.admin_level
        mode = stored_choice(self._service, "plan_thinking") or self._service.engine_setting("answer", "question_plan_thinking")
        return "deep" if mode == "always" else "automatic"

    def status(self) -> str:
        """The page's word for the AI now: "" when it leads, else the id of the reason it would not be used."""
        if not self.enabled():
            return WHY_OFF
        if LEASE.held_by_build:
            return WHY_BUILD
        return "" if self.ready_adapter() is not None else WHY_NO_MODEL

    def model_state(self) -> tuple[str, str]:
        """(the model service's state id, the model's name); ("", "") when the service can not tell."""
        reader = getattr(self._models, "state", None)
        try:
            state, name = reader() if callable(reader) else ("", "")
        except Exception:
            return "", ""
        return str(state), str(name)

    # ---- cancel ---------------------------------------------------------------------------------------------------------

    def cancel(self, principal_id: str, why: str = "") -> int:
        """Stops every AI question of this user (leaving the page, sign-out, "Answer without AI"). Returns how many."""
        with self._turn:
            tokens = tuple(self._tokens.get(principal_id, ()))
            for token in tokens:
                self._why_stopped[id(token)] = why
            self._turn.notify_all()
        for token in tokens:
            token.cancel()
        return len(tokens)

    def end_wording(self, principal_id: str) -> None:
        """The next question of this user ends a result text that is not finished."""
        with self._turn:
            tokens = tuple(self._wording.get(principal_id, ()))
            self._turn.notify_all()
        for token in tokens:
            token.cancel()

    def words_on(self) -> bool:
        """The switch for result texts, read now."""
        return admin_choice(self._service, "words_results") is True

    def word(self, principal_id: str, write: Callable[[Any], Any]) -> Any:
        """Runs `write(adapter)` in this model's line, one at a time; None when there is no model, no turn or it was ended."""
        adapter = self.ready_adapter()
        if adapter is None:
            return None
        token, ticket = CancelToken(), object()
        with self._turn:
            if len(self._line) > int(admin_choice(self._service, "waiting_limit")):
                return None
            self._line.append(ticket)
            self._tokens.setdefault(principal_id, set()).add(token)
            self._wording.setdefault(principal_id, set()).add(token)
        try:
            self._wait_turn(ticket, token)
            result = write(_CancelProxy(adapter, token))
            return None if token.is_cancelled() else result
        except (AiStopped, _TooLong):
            return None
        finally:
            with self._turn:
                if ticket in self._line:
                    self._line.remove(ticket)
                for held in (self._tokens, self._wording):
                    owned = held.get(principal_id)
                    if owned is not None:
                        owned.discard(token)
                        if not owned:
                            held.pop(principal_id, None)
                self._why_stopped.pop(id(token), None)
                self._turn.notify_all()

    # ---- the loop's own question back -------------------------------------------------------------------------------------

    def _take_pending(self, principal_id: str, conversation_id: str, question: str) -> tuple[str, str] | None:
        with self._pending_lock:
            pending = self._pending.pop((principal_id, conversation_id), None)
        if pending is None or question not in pending[1]:
            return None
        return pending[0], question

    def _keep_pending(self, principal_id: str, conversation_id: str, question: str, choices: tuple[str, ...]) -> None:
        with self._pending_lock:
            self._pending[(principal_id, conversation_id)] = (question, choices)
            while len(self._pending) > int(self._service.engine_setting("app_main", "release_records_max")):
                self._pending.pop(next(iter(self._pending)))

    # ---- one question ---------------------------------------------------------------------------------------------------

    def try_answer(self, engine: Any, question: str, principal_id: str, conversation_id: str, call: Any, *,
                   user_level: str | None = None) -> tuple[AiOutcome | None, str]:
        """(the loop's outcome, "") when the AI led; (None, reason id) when the calculated path must answer.
        Raises `AiStopped` when the user stopped the work, `EgressBlockedError` as it is (a safety stop, never a fallback)."""
        if not self.enabled():
            return None, WHY_OFF
        if LEASE.held_by_build:
            return None, WHY_BUILD
        adapter = self.ready_adapter()
        if adapter is None:
            return None, WHY_NO_MODEL
        settings = ThinkingSettings.read(self._service)  # W3: fresh for this question
        level = settings.policy.effective(user_level)
        token = CancelToken()
        ticket = object()
        with self._turn:
            if len(self._line) > int(admin_choice(self._service, "waiting_limit")):
                return None, WHY_BUSY
            self._stop_warm()
            self._line.append(ticket)
            self._tokens.setdefault(principal_id, set()).add(token)
        try:
            try:
                self._wait_turn(ticket, token)
            except _TooLong:
                return None, WHY_BUSY
            except AiStopped:
                return None, self._stopped_why(token)
            asked = self._take_pending(principal_id, conversation_id, question)
            original, choice = asked if asked is not None else (question, None)
            loop = self._loop_factory(engine, self._loop_model(_CancelProxy(adapter, token), effort(self._service, level)),
                                      thinking=settings.policy)
            try:
                result = loop.run(original, principal_id, conversation_id, thinking=user_level, clarification_choice=choice,
                                  call=call)
            except EgressBlockedError:
                raise
            except Exception:
                if token.is_cancelled():
                    return None, self._stopped_why(token)
                return None, WHY_FAILED
            if token.is_cancelled():
                return None, self._stopped_why(token)
            if self._models is not None and self._tested_adapter() is not adapter:
                return None, WHY_FAILED  # the model died or was replaced during the question: its reply is not trusted
            if result.clarification_choices:
                self._keep_pending(principal_id, conversation_id, original, result.clarification_choices)
            elif result.answer.message_id:
                # ids and counts only: why the AI's own answer was not used
                _LOG.info("%s=%s steps=%s", WHY_NO_SAFE, result.answer.message_id, result.steps)
                return None, WHY_NO_SAFE
            return AiOutcome(result, result.thoughts, result.thoughts_left_out, level, self.model_state()[1]), ""
        finally:
            with self._turn:
                if ticket in self._line:
                    self._line.remove(ticket)
                owned = self._tokens.get(principal_id)
                if owned is not None:
                    owned.discard(token)
                    if not owned:
                        self._tokens.pop(principal_id, None)
                self._why_stopped.pop(id(token), None)
                self._turn.notify_all()

    def used(self, *, view: bool = False) -> None:
        """Somebody uses the app (`view`: a page is looked at): the running learning call is stopped and the learning stays
        quiet until nobody has done anything for `ai.learn_quiet_minutes`. After "Learn now" looking does not stop it."""
        with self._turn:
            if view and self._at_once:
                return
            self._at_once = False
            self._used_at = self._clock()
            self._stop_learning()

    def learn_at_once(self) -> None:
        with self._turn:
            self._at_once = True

    def stop_learning(self) -> None:
        with self._turn:
            self._stop_learning()

    def learn_wait(self) -> float:
        """Seconds until the learning may go on; 0 = now."""
        with self._turn:
            if self._at_once or self._used_at is None:
                return 0
            quiet = 60 * float(admin_choice(self._service, "learn_quiet_minutes"))
            return max(0, self._used_at + quiet - self._clock())

    def _stop_learning(self) -> None:
        """Called with the line held."""
        if self._learning is not None:
            self._learning.cancel()
            self._learning = None
            self.gave_way += 1

    def idle(self) -> bool:
        """Nobody is waiting for the model."""
        with self._turn:
            return all(ticket is self._warm_ticket for ticket in self._line)  # an advance reading is nobody waiting

    def learn_form(self, text: str, *, system_prompt: str, schema: Mapping[str, Any], think: bool, seconds: float,
                   max_tokens: int) -> dict[str, Any] | None:
        """run-layer L3: one call of the background learning, in the same line; also while the AI answers no questions.
        The learning gives way: what the next question starts with is read first."""
        if self.before_learning is not None:
            self.before_learning()
        return self.plan_form(text, "", system_prompt=system_prompt, schema=schema, think=think, seconds=seconds,
                              max_tokens=max_tokens, schema_name="table_words", answering=False)

    def count_tokens(self, text: str) -> int:
        """The length of a text for the model, by the model's own tokenizer; a company server has none: a generous estimate."""
        adapter = self.ready_adapter()
        counter = getattr(adapter, "count_tokens", None)
        found = counter(text) if callable(counter) else None
        return found if found is not None else len(text) // int(self._service.engine_setting("answer", "chars_per_token")) + 1

    def plan_form(self, question: str, principal_id: str, *, system_prompt: str, schema: Mapping[str, Any], think: bool,
                  seconds: float, max_tokens: int, schema_name: str = "query_form",
                  answering: bool = True, deadline: float | None = None, free_text: str = "",
                  prompt_tokens_before: int | None = None, grammar: str = "") -> dict[str, Any] | None:
        """run-ask-plan: ONE call of the ready model for the plan form of a question, in the same line as the other AI
        questions and stopped by the same buttons. None: no usable form in time (the plans written by code stand in)."""
        adapter = self.ready_adapter() if not answering or self.enabled() else None
        if adapter is None:
            return None
        self._last_model_metrics = {}
        token, ticket = CancelToken(), object()
        with self._turn:
            if len(self._line) > int(admin_choice(self._service, "waiting_limit")):
                return None
            if not answering and self.learn_wait():  # somebody came between the learner's look and this call
                self.gave_way += 1
                return None
            # its own beginning is being read: stopping it would leave the server busy and the question short of time
            waits_for_reading = answering and self._warm is not None and self._warm_text == system_prompt
            if waits_for_reading:
                self._stop_learning()
            else:
                self._stop_warm()
            if not answering:
                self._learning = token
            self._line.append(ticket)
            self._tokens.setdefault(principal_id, set()).add(token)
        trace: list[dict[str, Any]] = []
        token_counter = getattr(adapter, "count_tokens", None)
        try:
            prompt_tokens = token_counter(system_prompt + "\n" + question) if callable(token_counter) else None
        except Exception:
            prompt_tokens = None
        kinds = schema.get("properties", {})
        call = ("rewrite" if "question" in kinds else "word" if "number" in kinds
                else "direct" if "words_not_understood" in schema["required"] else "way1")
        began = time.monotonic()
        try:
            self._wait_turn(ticket, token)
            if deadline is not None and waits_for_reading:  # the question keeps its full time
                deadline += time.monotonic() - began
            if deadline is not None:  # dialog31: the wait in the line counts against the question's own deadline
                seconds = min(seconds, deadline - time.monotonic())
                if seconds <= 0:
                    return None
            reply = adapter.complete_json(question, set(schema["required"]), system_prompt=system_prompt,
                                         schema_name=schema_name, schema=schema, deadline=time.monotonic() + seconds,
                                         cancel=token, call_timeout_sec=seconds, max_tokens=max_tokens, trace=trace,
                                         **(self._place(system_prompt) if answering else self._spare_place()),
                                         retry_limit=int(self._service.engine_setting("answer", "question_plan_retries")),
                                         template_args={"enable_thinking": think},
                                         **({"free_text": free_text} if free_text else {}),
                                         **({"grammar": grammar} if grammar else {}))
            if token.is_cancelled():
                return None
            if answering:  # the server holds this text now, so a later question has nothing to read again
                mark = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()
                with self._turn:
                    self._read.add(mark)
            return reply["parsed"]
        except EgressBlockedError:
            raise
        except Exception as error:  # late, busy, a broken form, a model that died: no model reading
            # why a reply came and went: the kind of fault and the sizes only, never a word of the question or the reply
            written = [(r.get("timings") or {}).get("predicted_n") for r in trace]
            logging.getLogger(__name__).warning("ai_no_reply fault=%s pieces_written=%s pieces_allowed=%s seconds=%.1f",
                                                type(error).__name__, written, max_tokens, time.monotonic() - began)
            if answering and token.is_cancelled():
                self._stopped_why(token)  # leaving the page or signing out ends the question (AiStopped)
            return None
        finally:
            for record in trace:  # where the seconds went: figures only, no words
                times = record.get("timings") or {}
                raw = str(record.get("raw") or "")
                actual_prompt_tokens = times.get("prompt_n", prompt_tokens)
                before_tokens = prompt_tokens_before if prompt_tokens_before is not None else prompt_tokens
                self._last_model_metrics = {"prompt_tokens": actual_prompt_tokens,
                                            "prompt_tokens_before": before_tokens,
                                            "prompt_tokens_after": prompt_tokens,
                                            "id_tokens_saved": before_tokens - prompt_tokens
                                            if isinstance(before_tokens, (int, float)) and
                                            isinstance(prompt_tokens, (int, float)) else None,
                                            "cache_tokens": times.get("cache_n", times.get("cached_tokens", 0)),
                                            "prompt_ms": times.get("prompt_ms"),
                                            "output_tokens": times.get("predicted_n", times.get("completion_tokens")),
                                            "output_ms": times.get("predicted_ms")}
                _LOG.warning("PLAN-MODEL time call=%s seconds=%.1f reply_chars=%d blank_chars=%d %s", call,
                             time.monotonic() - began, len(raw), sum(c.isspace() for c in raw), " ".join(f"{k}={v}" for k, v in sorted(times.items()) if isinstance(v, (int, float))))
            with self._turn:
                self._line.remove(ticket)
                if self._learning is token:
                    self._learning = None
                self._tokens.get(principal_id, set()).discard(token)
                self._why_stopped.pop(id(token), None)
                self._turn.notify_all()

    def _place(self, system_prompt: str, *, take: bool = False) -> dict[str, int]:
        """The server slot of a beginning that was read ahead, so that no other reading writes over it. A text that was not
        read ahead gets none: the server then picks the slot that holds most of it."""
        slots = int(self._service.engine_setting("answer", "stable_beginning_slots"))
        mark = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()
        with self._turn:
            if mark not in self._places:
                if not take or slots <= 0:
                    return {}
                self._read.discard(mark)
                self._places[mark] = (min(set(range(slots)) - set(self._places.values())) if len(self._places) < slots
                                      else self._places.popitem(last=False)[1])
            self._places.move_to_end(mark)
            return {"id_slot": self._places[mark]}

    def has_read(self, system_prompt: str) -> bool:
        """The server holds this text: it was read to the end and no later one took its slot."""
        mark = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()
        with self._turn:
            return mark in self._read and mark in self._places

    def reads_ahead(self) -> bool:
        """The app reads lists in advance on this model server."""
        adapter = self.ready_adapter()
        return (self.before_learning is not None and int(self._service.engine_setting("answer", "stable_beginning_slots")) > 0
                and not getattr(getattr(adapter, "_slot", None), "company_endpoint", False))

    def _spare_place(self) -> dict[str, int]:
        """A server slot for the learning: a free one, else the one unused longest, which then counts as not read."""
        slots = int(self._service.engine_setting("answer", "stable_beginning_slots"))
        with self._turn:
            if not self._places or slots <= 0:
                return {}
            if len(self._places) >= slots:
                mark, place = self._places.popitem(last=False)
                self._read.discard(mark)
                return {"id_slot": place}
            return {"id_slot": max(set(range(slots)) - set(self._places.values()))}

    def _stop_warm(self) -> None:
        """Called with the line held: a question never waits for an advance reading or for the background learning."""
        if self._warm is not None:
            self._warm.cancel()
        self._stop_learning()

    def server_starts(self) -> int:
        """How often the model server was started: a new one has read nothing."""
        return int(getattr(self._models, "server_starts", 0))

    def forget_read(self) -> None:
        with self._turn:
            self._places.clear()

    def close_reading(self) -> None:
        """The app closes: a running advance reading is stopped and no further one starts."""
        with self._turn:
            self._closing = True
            self._stop_warm()

    def warm(self, system_prompt: str, seconds: float) -> bool:
        """The model reads the beginning of later questions now, while nobody waits; the server keeps what it has read.
        False: not done (no local model, somebody waits, stopped by a question or too slow)."""
        adapter = self.ready_adapter() if self.enabled() else None
        if adapter is None or getattr(getattr(adapter, "_slot", None), "company_endpoint", False):
            return False  # nothing is sent to a company server that nobody asked for
        token, ticket = CancelToken(), object()
        with self._turn:
            if self._line or self._closing:
                return False
            self._line.append(ticket)
            self._warm, self._warm_ticket, self._warm_text = token, ticket, system_prompt
        began, trace = time.monotonic(), []
        try:
            adapter.complete_json(".", set(), system_prompt=system_prompt, schema_name="warm",
                                  schema={"type": "object", "properties": {}, "additionalProperties": False},
                                  deadline=began + seconds, cancel=token, call_timeout_sec=seconds, max_tokens=8,
                                  trace=trace, retry_limit=0, template_args={"enable_thinking": False},
                                  abandon_seconds=float(self._service.engine_setting("answer", "stable_beginning_stop_seconds")),
                                  **self._place(system_prompt, take=True))
            if not token.is_cancelled():
                with self._turn:
                    self._read.add(hashlib.sha256(system_prompt.encode("utf-8")).hexdigest())
            return not token.is_cancelled()
        except EgressBlockedError:
            raise
        except Exception:
            return False
        finally:
            times = (trace[0].get("timings") or {}) if trace else {}
            _LOG.warning("PLAN-MODEL time call=warm seconds=%.1f %s", time.monotonic() - began,
                         " ".join(f"{k}={v}" for k, v in sorted(times.items()) if isinstance(v, (int, float))))
            with self._turn:
                self._line.remove(ticket)
                self._warm = self._warm_ticket = None
                self._turn.notify_all()

    def _stopped_why(self, token: CancelToken) -> str:
        """"Answer without AI": the calculated path answers this same question (WHY_WITHOUT). Leaving the page or signing out:
        `AiStopped`, nothing of the question is shown."""
        with self._turn:
            why = self._why_stopped.get(id(token))
        if why == WHY_WITHOUT:
            return WHY_WITHOUT
        raise AiStopped()

    def _wait_turn(self, ticket: object, token: CancelToken) -> None:
        """In order, one at a time; at most `ai.wait_seconds` in the line (then the calculated path answers)."""
        limit = float(admin_choice(self._service, "wait_seconds"))
        until = self._clock() + limit
        with self._turn:
            while self._line and self._line[0] is not ticket:
                if token.is_cancelled():
                    raise AiStopped()
                left = until - self._clock()
                if left <= 0:
                    raise _TooLong()
                self._turn.wait(timeout=left)
            if token.is_cancelled():
                raise AiStopped()


class _TooLong(Exception):
    pass
