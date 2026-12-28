"""Model-led answer loop (LOOP-SPEC 1-9): the model chooses reads and typed finish blocks; code renders every figure sentence.

Bounds are settings: `answer.max_llm_calls_per_question`, `conversation.max_answer_sec`, and
`answer.max_queries_per_question`. Each reply is schema checked; an invalid step gets one repair, a repeated tool call stops the loop,
and a reached limit returns an honest message with the cells already read.

`finish` contains figure, change, ranking, table, source, and remark blocks. The renderer takes every label, group, date, value, unit,
comparison, ranking, state note, and source quote from the corresponding cell or passage. Remarks have no data claim. Release uses the
same freshness check, rights check, policy-gate release, and audit record as the fixed path; loop responses are never cached.

Thinking (LOOP-SPEC 9, OWN-26): interface only for now (`ThinkingPolicy`, `LoopResult.thoughts`). Thoughts never reach the answer
text, an export, the cache or the audit; they are dropped when they hold a hidden name or a masked value.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping, Protocol, Sequence

from autorag.engine import answer_engine as ae
from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import formula_ast as fa
from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import loop_tools as lt
from autorag.engine import loop_setting_values, loop_string_values
from autorag.engine import policy_gate as pg
from autorag.engine.config import get_message
from autorag.engine.stop_errors import ModelAdapterError, ModelStoppedError

KIND = "loop"
FINISH = "finish"
ASK = "ask"
_SEARCH = "search_documents"
_STEP_ORDER = ("thought", "tool", "args")  # the order the model writes them in: think, choose, fill
_STEP_KEYS = frozenset(_STEP_ORDER)
_PROMPT_KEY = "loop_system_prompt"
_SCHEMA_NAME = "loop_step"
MSG_NUMBER, MSG_LIMIT, MSG_STOPPED, MSG_UNKNOWN_REF = "MSG-LOOP-01", "MSG-LOOP-02", "MSG-LOOP-03", "MSG-LOOP-04"
MSG_CLAIM, MSG_NO_DOCS, MSG_BAD_STEP, MSG_TABLE = "MSG-LOOP-05", "MSG-LOOP-06", "MSG-LOOP-07", "MSG-LOOP-08"
MSG_PERIODS, MSG_NEWEST, MSG_ALL_ASSUMED = "MSG-LOOP-14", "MSG-LOOP-15", "MSG-LOOP-16"
MSG_NO_CONVERSATION = "UI-CONVERSATION-NOT-FOUND"  # onecore O6: a loop answer needs a conversation
MSG_LIMIT_NONE, MSG_STOPPED_NONE, MSG_TABLE_NONE = "MSG-LOOP-20", "MSG-LOOP-21", "MSG-LOOP-22"  # never a heading without figures
WHY_FIELDS, WHY_UNKNOWN_TOOL = "fields", "unknown_tool"
WHY_ARGS_NOT_JSON, WHY_ARGS_NOT_OBJECT = "args_not_json", "args_not_object"
WHY_ARGS_KEYS, WHY_ARGS_TYPES = "args_keys", "args_types"
_ROW_LIMITED = "MSG-SEM-16"
_LIMIT_STEPS, _LIMIT_TIME, _LIMIT_QUERIES = "answer.max_llm_calls_per_question", "conversation.max_answer_sec", \
    "answer.max_queries_per_question"
_LIMIT_THOUGHT = "answer.max_thought_chars"
_LEN_STEP, _LEN_THINKING, _LEN_FINAL = "answer.max_tokens_per_step", "answer.max_tokens_per_thinking_step", \
    "answer.max_tokens_final_text"
REASONING_OFF, REASONING_LOW = "off", "low"  # None = the server's default; "off" is for measuring runs, the app never sends it
REASONING_MEDIUM, REASONING_HIGH = "medium", "high"
_TEMPLATE_ARGS = {REASONING_OFF: {"enable_thinking": False},
                  **{e: {"reasoning_effort": e} for e in (REASONING_LOW, REASONING_MEDIUM, REASONING_HIGH)}}
# LOOP-SPEC 2: the draft goes back ONCE; LOOP-SPEC 6: the cause reminder comes ONCE; S3: one repair try for a bad step

# argument schema of every tool: name -> (required, optional), each argument with its JSON type
_STR, _LIST = str, list
TOOL_ARGS: dict[str, tuple[dict[str, type], dict[str, type]]] = {
    "find": ({"text": _STR}, {}),
    "query": ({"measure": _STR, "period": _STR}, {"filters": _LIST}),
    "compare": ({"measure": _STR, "period": _STR, "compare_to": _STR}, {"filters": _LIST}),
    "trend": ({"measure": _STR, "period": _STR, "unit": _STR}, {"filters": _LIST}),
    "breakdown": ({"measure": _STR, "dimension": _STR, "period": _STR}, {"filters": _LIST}),
    "explain": ({"measure": _STR}, {}),
    "search_documents": ({"text": _STR}, {}),
    ASK: ({"about": _STR}, {}),
    FINISH: ({"blocks": _LIST}, {}),
}


def _arg_schema(name: str, kind: type) -> dict[str, Any]:
    if kind is _LIST:
        if name == "blocks":
            return {"type": "array", "items": {"anyOf": [
                _object({"type": {"type": "string", "const": block_type}, "ref": {"type": "string", "minLength": 1}},
                        ("type", "ref")) for block_type in ("figure", "change")
            ] + [
                _object({"type": {"type": "string", "const": "ranking"}, "result": {"type": "string"},
                         "which": {"type": "string", "enum": ["highest", "lowest"]}}, ("type", "result", "which")),
                _object({"type": {"type": "string", "const": "table"}, "result": {"type": "string"}}, ("type", "result")),
                _object({"type": {"type": "string", "const": "source"}, "passage": {"type": "string"}}, ("type", "passage")),
                _object({"type": {"type": "string", "const": "remark"}, "text": {"type": "string"}}, ("type", "text")),
            ]}}
        return {"type": "array", "items": _object({"dimension": {"type": "string"}, "member": {"type": "string"}},
                                                  ("dimension", "member"))}
    if name == "unit":
        return {"type": "string", "enum": [lt.DAY, lt.WEEK, lt.MONTH]}
    if name == "about":
        return {"type": "string", "enum": ["measure", "group", "period"]}
    return {"type": "string", "minLength": 1}


def _object(properties: Mapping[str, Any], required: Sequence[str]) -> dict[str, Any]:
    return {"type": "object", "properties": dict(properties), "required": list(required), "additionalProperties": False}


def step_schema(tools: Sequence[str], max_thought_chars: int) -> dict[str, Any]:
    """The replies the server's grammar allows for one step: one branch per offered tool, each with that tool's own argument
    object. It only narrows what the model can write; `parse_step` and the tools check everything again."""
    branches = []
    for tool in tools:
        required, optional = TOOL_ARGS[tool]
        args = _object({k: _arg_schema(k, t) for k, t in {**required, **optional}.items()}, tuple(required))
        values = ({"type": "string", "maxLength": max_thought_chars}, {"type": "string", "const": tool}, args)
        branches.append(_object(dict(zip(_STEP_ORDER, values)), _STEP_ORDER))
    return {"anyOf": branches}


class LoopModel(Protocol):
    def next_step(self, system: str, transcript: str, *, deadline: float | None,
                  schema: Mapping[str, Any] | None = None, max_tokens: int | None = None) -> Mapping[str, Any]: ...


class AdapterLoopModel:
    """The real local model through THE model client (`LocalModelAdapter.complete_json`: loopback llama-server, grammar-constrained
    JSON, deadline, egress guard, its own audit)."""

    def __init__(self, adapter: Any, *, reasoning: str | None = None, trace: list[dict[str, Any]] | None = None,
                 retry_limit: int | None = None) -> None:
        self._adapter = adapter
        self._trace = trace  # measuring runs on invented data only
        self._template_args = _TEMPLATE_ARGS.get(reasoning or "")
        self.thinks = reasoning != REASONING_OFF
        self.retry_limit = retry_limit

    def next_step(self, system: str, transcript: str, *, deadline: float | None,
                  schema: Mapping[str, Any] | None = None, max_tokens: int | None = None) -> Mapping[str, Any]:
        result = self._adapter.complete_json(
            transcript, set(_STEP_KEYS), system_prompt=system, schema_name=_SCHEMA_NAME, deadline=deadline,
            call_timeout_sec=None if deadline is None else max(0.0, deadline - time.monotonic()),
            retry_note=lambda why: _message(MSG_BAD_STEP, why=why), retry_limit=self.retry_limit, schema=schema,
            max_tokens=max_tokens, template_args=self._template_args,
            trace=self._trace, **({"cut_template_args": _TEMPLATE_ARGS[REASONING_LOW]} if self.thinks else {}))
        return result["parsed"]


# ---- thinking (LOOP-SPEC 9): interface only ---------------------------------------------------------------------------------

LEVELS = ("fast", "automatic", "deep")  # ordered by how much thinking they allow


@dataclass(frozen=True)
class ThinkingPolicy:
    """The admin's level, the highest level allowed, and the switch "users may choose" (default off). Enforced on the server: a
    user's own choice counts only with the switch on and never above the highest level. No page and no setting yet (KIT list)."""
    admin_level: str
    max_level: str
    users_may_choose: bool = False
    show_thoughts: bool = True

    def effective(self, user_choice: str | None = None) -> str:
        if user_choice is None or not self.users_may_choose or user_choice not in LEVELS:
            chosen = self.admin_level
        else:
            chosen = user_choice
        if LEVELS.index(chosen) > LEVELS.index(self.max_level):
            return self.max_level
        return chosen


@dataclass(frozen=True)
class LoopSettings:
    max_steps: int
    max_seconds: float
    max_queries: int
    inline_catalogue_max: int | None = None
    clarification_choices_max: int | None = None

    @classmethod
    def from_config(cls, config: Any, settings: Any) -> "LoopSettings":
        return cls(int(config.get(_LIMIT_STEPS)), float(config.get(_LIMIT_TIME)), int(config.get(_LIMIT_QUERIES)),
                   loop_setting_values.get(settings, "inline_catalogue_limit"),
                   loop_setting_values.get(settings, "clarification_choices_max"))


@dataclass(frozen=True)
class StepLimits:
    """How much one step of the model may write."""
    max_thought_chars: int
    tokens_step: int
    tokens_thinking: int
    tokens_final: int

    @classmethod
    def from_config(cls, config: Any) -> "StepLimits":
        return cls(*(int(config.get(k)) for k in (_LIMIT_THOUGHT, _LEN_STEP, _LEN_THINKING, _LEN_FINAL)))

    def tokens(self, thinks: bool, may_answer: bool) -> int:
        """The most one reply may hold: more for a thinking model, and room for the text once there is something to write."""
        base = self.tokens_thinking if thinks else self.tokens_step
        return max(base, self.tokens_final) if may_answer else base


@dataclass(frozen=True)
class LoopResult:
    answer: ae.Answer
    thoughts: str = ""  # for the asking user's closed fold-out only; never in answer text, export, cache or audit
    thinking_level: str = ""
    steps: int = 0
    cells: tuple[lt.Cell, ...] = ()
    clarification_about: str = ""
    clarification_choices: tuple[str, ...] = ()
    thoughts_left_out: bool = False  # ai-wire W3: there were thoughts, the hidden-name check took them out (one sentence instead)


class ClarificationStore:
    """Process-shared, one-use clarification context keyed by the authenticated principal and conversation."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._items: dict[tuple[str, str, str], tuple[str, float]] = {}

    def put(self, principal: str, conversation: str, question: str, about: str, ttl: float) -> None:
        with self._lock:
            now = self._clock()
            for key, pending in tuple(self._items.items()):
                if pending[1] <= now:
                    self._items.pop(key, None)
            self._items[(principal, conversation, question)] = (about, now + ttl)

    def take(self, principal: str, conversation: str, question: str) -> str | None:
        key = principal, conversation, question
        with self._lock:
            pending = self._items.pop(key, None)
        if pending is None or pending[1] <= self._clock():
            return None
        return pending[0]


_DEFAULT_CLARIFICATION_STORE = ClarificationStore()


def _proposal_strings() -> Mapping[str, str]:
    return loop_string_values.load()


def _loop_text(key: str) -> str:
    try:
        return get_message(key)
    except Exception:
        return str(_proposal_strings()[key])


class StepError(Exception):
    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


class _Bounce(Exception):
    """The draft goes back to the model with this text."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class _Remind(_Bounce):
    """LOOP-SPEC 6: documents not searched yet (its own single try, apart from the draft's)."""


def parse_step(reply: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The step checked against the schema: the three fields, a known tool, its arguments with their types and nothing else."""
    if not isinstance(reply, Mapping) or set(reply) != set(_STEP_KEYS):
        raise StepError(WHY_FIELDS)
    tool = reply.get("tool")
    if not isinstance(tool, str) or tool not in TOOL_ARGS:
        raise StepError(WHY_UNKNOWN_TOOL)
    raw = reply.get("args")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            raise StepError(WHY_ARGS_NOT_JSON) from None
    if not isinstance(raw, dict):
        raise StepError(WHY_ARGS_NOT_OBJECT)
    required, optional = TOOL_ARGS[tool]
    if not set(required) <= set(raw) or not set(raw) <= set(required) | set(optional):
        raise StepError(WHY_ARGS_KEYS)
    for key, value in raw.items():
        kind = {**required, **optional}[key]
        if not isinstance(value, kind) or (kind is _STR and not value.strip()):
            raise StepError(WHY_ARGS_TYPES)
    if tool == FINISH:
        for block in raw["blocks"]:
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                raise StepError(WHY_ARGS_TYPES)
            kind = block["type"]
            required = {"figure": {"type", "ref"}, "change": {"type", "ref"},
                        "ranking": {"type", "result", "which"}, "table": {"type", "result"},
                        "source": {"type", "passage"}, "remark": {"type", "text"}}.get(kind)
            if required is None or set(block) != required or any(not isinstance(block[key], str) or not block[key].strip()
                                                                 for key in required - {"type"}):
                raise StepError(WHY_ARGS_TYPES)
            if kind == "ranking" and block["which"] not in ("highest", "lowest"):
                raise StepError(WHY_ARGS_TYPES)
    return tool, raw


def _message(message_id: str, **fields: str) -> str:
    try:
        return get_message(message_id, **fields)
    except Exception:  # an id the kit does not carry yet: the id and its fields, never a text written in code
        return " ".join([message_id, *(f"{k}={v}" for k, v in fields.items())])


def _says_one_of(text: str, values: Sequence[str]) -> bool:
    """One of `values` stands in `text`, however it is spaced, broken over lines or written with capitals."""
    folded = text.casefold()
    return any(re.search(r"(?<![^\W_])" + r"\s*".join(map(re.escape, "".join(value.casefold().split()))) + r"(?![^\W_])",
                         folded) for value in values if value.strip())


def _has(words: Sequence[str], text: str) -> list[tuple[int, int]]:
    return language.phrase_spans(text, words)


_QUARTERS = ("q1", "q2", "q3", "q4")  # the notation the verifier already reads as a period


class AnswerLoop:
    """Runs one question on an existing `AnswerEngine` (the same gate, connector, release, audit, entrypoint and catalogue)."""

    def __init__(self, engine: ae.AnswerEngine, model: LoopModel, *, system_prompt: str | None = None,
                 clock: Callable[[], float] = time.monotonic, thinking: ThinkingPolicy | None = None,
                 progress: Callable[[str], None] | None = None,
                 clarifications: ClarificationStore | None = None) -> None:
        self.e, self.model, self._clock = engine, model, clock
        self._progress = progress or (lambda _stage: None)
        self._clarifications = clarifications or _DEFAULT_CLARIFICATION_STORE
        self._clarification_ttl = loop_setting_values.get(engine._service, "pending_clarification_ttl_sec")  # noqa: SLF001
        if isinstance(model, AdapterLoopModel):
            model.retry_limit = loop_setting_values.get(engine._service, "malformed_output_retries")  # noqa: SLF001
        self._system = system_prompt if system_prompt is not None else engine._service.load_prompt(_PROMPT_KEY)  # noqa: SLF001
        self.thinking = thinking
        self._settings = av.VerifierSettings.from_config(engine._config)  # noqa: SLF001
        language.loop_words()  # start check: the claim word lists must be there

    # ---- entry ------------------------------------------------------------------------------------------------------------

    def answer(self, question: str, principal_id: str, conversation_id: str, *, thinking: str | None = None,
               clarification_choice: str | None = None) -> LoopResult:
        if not conversation_id.strip():
            raise ValueError(_message(MSG_NO_CONVERSATION))
        engine = self.e
        call = ae._Call()  # noqa: SLF001 - the engine's own per-answer record for its audit row
        try:
            try:
                result = self.run(question, principal_id, conversation_id, thinking=thinking,
                                  clarification_choice=clarification_choice, call=call)
            except Exception as error:
                engine._record_failure(principal_id, error, call)  # noqa: SLF001
                raise
            engine._record(principal_id, result.answer, call)  # noqa: SLF001 - thoughts are never part of the record
            return result
        finally:
            engine._tls.catalogue = None  # noqa: SLF001

    def run(self, question: str, principal_id: str, conversation_id: str, *, thinking: str | None = None,
            clarification_choice: str | None = None, call: Any = None) -> LoopResult:
        """ai-wire W2: one loop answer WITHOUT the audit record: the caller (`AnswerEngine.answer`) records it with `call`, after
        the same exits as every other answer. `answer` above is this plus the record (measuring runs and the loop tests)."""
        if not conversation_id.strip():
            raise ValueError(_message(MSG_NO_CONVERSATION))
        engine = self.e
        call = call if call is not None else ae._Call()  # noqa: SLF001
        clarification = None
        if clarification_choice is not None:
            about = self._clarifications.take(principal_id, conversation_id, question)
            if about is not None:
                clarification = about, clarification_choice
        engine._egress.ensure_healthy()  # noqa: SLF001
        try:
            result = self._on_generation(question, principal_id, thinking, clarification, call)
        except ae._Stop as stop:  # noqa: SLF001
            result = LoopResult(stop.answer)
        result = replace(result, answer=engine._hidden_now_pass(engine._worded(result.answer)))  # noqa: SLF001
        if result.clarification_about:
            self._clarifications.put(principal_id, conversation_id, question, result.clarification_about,
                                     self._clarification_ttl)
        return result

    def _on_generation(self, question: str, principal_id: str, thinking: str | None,
                       clarification: tuple[str, str] | None = None, call: ae._Call | None = None) -> LoopResult:
        engine = self.e
        if not ar.is_english(question):
            raise ae._Stop(ae.Answer(KIND, message_id=ar.MSG_NOT_ENGLISH))  # noqa: SLF001
        generation = None
        if engine._catalogue_for is not None:  # noqa: SLF001
            generation = engine._store.active_generation()  # noqa: SLF001
            engine._tls.catalogue = engine._catalogue_for(generation) if generation is not None else None  # noqa: SLF001
        cat = engine._catalogue  # noqa: SLF001
        session_today = lt.session_today(engine)
        hidden_key = hashlib.sha256(json.dumps(sorted(cat.hidden_names), ensure_ascii=False).encode("utf-8")).hexdigest()
        keyed = json.dumps([KIND, question, session_today.isoformat(), engine._gate.masking(), hidden_key,  # noqa: SLF001
                            cat.model_fingerprint], ensure_ascii=False, sort_keys=True)
        handoff = engine._prepare(keyed, principal_id, (cat.source_id,) if cat.source_id else (), (), KIND)  # noqa: SLF001
        if engine._catalogue_for is not None and not engine._store.only_words_since(generation, handoff.pin.generation):  # noqa: SLF001
            raise ae._Stop(ae.Answer(KIND, message_id=pg.MSG_CHANGED))  # noqa: SLF001 - never answer from another generation
        if not handoff.authorization.allowed:
            raise ae._Stop(self._access_denied())  # noqa: SLF001 - identity set by the server, refused before any read
        stale = engine._stale(handoff)  # noqa: SLF001
        if stale is not None:
            raise ae._Stop(ae.Answer(KIND, message_id=stale))  # noqa: SLF001
        members = tuple(cat.member_reader(principal_id)) if cat.member_reader is not None else tuple(cat.members)
        members, few_values = engine.members_for_model(members, question, principal_id)  # refuse37: the one source
        session = lt.ToolSession(engine=engine, principal_id=principal_id, handoff=handoff, today=session_today,
                                 week_start=lt.session_week_start(engine),
                                 max_queries=LoopSettings.from_config(engine._config, engine._service).max_queries,  # noqa: SLF001
                                 members=members, few_values=few_values, question=question)
        box = lt.Toolbox(session)
        session.restricted_names = self._restricted_names(box)
        if call is not None:
            call.restricted_names = session.restricted_names
        session.deadline = self._clock() + LoopSettings.from_config(engine._config, engine._service).max_seconds
        level = self.thinking.effective(thinking) if self.thinking is not None else ""
        with fa.one_context():
            out, steps, thoughts, pending = self._loop(question, box, clarification)
        out = self._release(self._with_core_notes(out, session), handoff, session)
        shown = self._thoughts(thoughts, box)
        left_out = not shown and self.thinking is not None and self.thinking.show_thoughts and any(t.strip() for t in thoughts)
        return LoopResult(out, thoughts=shown, thinking_level=level, steps=steps, thoughts_left_out=left_out,
                          cells=tuple(session.cells.values()),
                          clarification_about=pending[0] if pending else "",
                          clarification_choices=pending[1] if pending else ())

    # ---- the loop ---------------------------------------------------------------------------------------------------------

    def _loop(self, question: str, box: lt.Toolbox,
              clarification: tuple[str, str] | None = None) -> tuple[ae.Answer, int, list[str], tuple[str, tuple[str, ...]] | None]:
        settings = LoopSettings.from_config(self.e._config, self.e._service)  # noqa: SLF001
        started = self._clock()
        transcript: list[dict[str, Any]] = [{"question": self._safe_text(question, box)}]
        inline_catalogue = self._inline_catalogue(box, settings.inline_catalogue_max)
        if inline_catalogue is not None:
            transcript.append({"available": inline_catalogue})
        if clarification is not None:
            about, choice = clarification
            choices, _fallback = self._ask_choices(box, about, question, settings.clarification_choices_max)
            if choice not in choices:
                return self._table(box), 0, [], None
            transcript.append({"clarification": {"about": about, "choice": choice}})
        seen: set[str] = set()
        successful_results: dict[str, Any] = {}
        replayed: set[str] = set()
        thoughts: list[str] = []
        repair_available = bounce_available = reminder_available = ask_correction_available = True
        ask_available = clarification is None
        steps = 0
        # a forecast: a time ahead, no past time named, and a measure of the app: the true reason at once, no choice of periods
        if (clarification is None and box._future_expression(question.casefold(), self._visible_names(box))  # noqa: SLF001
                and not av._days(question) and not self._asked_periods(question, box)  # noqa: SLF001
                and not self._ask_choices(box, "measure", question, None)[1]):
            return self._future_refusal(question, box), 0, [], None
        limits = StepLimits.from_config(self.e._config)  # noqa: SLF001
        names = [t for t in box.tools if t != _SEARCH or box.has_documents()] + [ASK, FINISH]
        schema = step_schema(names, limits.max_thought_chars)
        while steps < settings.max_steps:
            if self.e._gate.epoch() != box.s.handoff.authorization.acl_version:  # noqa: SLF001
                return ae.Answer(KIND, message_id=pg.MSG_CHANGED), steps, thoughts, None
            stale = self.e._stale(box.s.handoff)  # noqa: SLF001
            if stale is not None:
                return ae.Answer(KIND, message_id=stale), steps, thoughts, None
            remaining = settings.max_seconds - (self._clock() - started)
            if remaining <= 0:
                return self._limit(box, _LIMIT_TIME), steps, thoughts, None
            steps += 1
            finish_options = self._finish_options(box)
            if finish_options:
                transcript.append({"finish_options": finish_options})
            self._progress(_loop_text("LOOP-PROGRESS-THINKING"))
            try:
                reply = self.model.next_step(self._system, lt.dumps(transcript), deadline=self._clock() + remaining,
                                             schema=schema,
                                             max_tokens=limits.tokens(getattr(self.model, "thinks", False),
                                                                      bool(box.s.cells or box.s.passages)))
            except ModelStoppedError:
                return self._limit(box, _LIMIT_TIME), steps, thoughts, None
            except ModelAdapterError:  # the client already repeated once: refuse, no further call and no half answer
                return self._refused(box), steps, thoughts, None
            if self.e._gate.epoch() != box.s.handoff.authorization.acl_version:  # noqa: SLF001
                return ae.Answer(KIND, message_id=pg.MSG_CHANGED), steps, thoughts, None
            if isinstance(reply, Mapping) and isinstance(reply.get("thought"), str):
                thoughts.append(reply["thought"])
            try:
                tool, args = parse_step(reply)
            except StepError as error:
                if not repair_available:
                    return self._stopped(box), steps, thoughts, None
                repair_available = False
                transcript.append({"error": self._safe_text(_message(MSG_BAD_STEP, why=error.why), box)})
                continue
            key = lt.dumps([tool, args])
            if key in seen:
                if key not in successful_results or key in replayed:
                    return self._stopped(box), steps, thoughts, None
                replayed.add(key)
                transcript.append({"result": successful_results[key]})
                transcript.append({"notice": self._safe_text(_loop_text("LOOP-REPEAT-RESULT"), box)})
                continue
            seen.add(key)
            transcript.append({"step": {"tool": tool, "args": args}})
            if tool == FINISH:
                self._progress(_loop_text("LOOP-PROGRESS-CHECK"))
                try:
                    if reminder_available and self._needs_documents(question, box):
                        reminder_available = False
                        raise _Remind(_message(MSG_NO_DOCS))
                    blocks = self._shaped(question, args["blocks"], box)
                    answer = self._finish(blocks, box)
                    mismatch = self._question_mismatch(question, blocks, box)
                    if mismatch:
                        if bounce_available:
                            bounce_available = False
                            seen.discard(key)
                            transcript.append({"error": self._safe_text(
                                _loop_text("LOOP-ASKED-SHOWN").format(asked=mismatch[0], shown=mismatch[1]), box)})
                            continue
                        prefix = self._safe_text(_loop_text("LOOP-ASKED-SHOWN").format(
                            asked=mismatch[0], shown=mismatch[1]), box)
                        answer = replace(answer, text=f"{prefix} {answer.text}".strip())
                    return answer, steps, thoughts, None
                except _Bounce as bounce:
                    if not isinstance(bounce, _Remind):
                        if not bounce_available:
                            return self._table(box), steps, thoughts, None
                        bounce_available = False
                    seen.discard(key)  # a corrected draft may repeat the same text only once more (then stopped as repetition)
                    transcript.append({"error": self._safe_text(bounce.text, box)})
                    continue
            if tool == ASK:
                self._progress(_loop_text("LOOP-PROGRESS-CHOICE"))
                if args["about"] == "period" and box._future_expression(question.casefold(), self._visible_names(box)):  # noqa: SLF001
                    return self._future_refusal(question, box), steps, thoughts, None
                if not ask_available:
                    return self._table(box), steps, thoughts, None
                matched, fallback = self._ask_choices(box, args["about"], question, settings.clarification_choices_max)
                resolved = self._ask_resolved(box, args["about"], question, matched, fallback,
                                             bool(self._asked_periods(question, box)))
                if resolved:
                    if not ask_correction_available:
                        return self._table(box), steps, thoughts, None
                    ask_correction_available = False  # its own one-time correction: an earlier bounce does not take it away
                    seen.discard(key)
                    transcript.append({"error": self._safe_text(_loop_text("LOOP-ASK-RESOLVED-CORRECTION").format(
                        about=args["about"], value=resolved), box)})
                    continue
                if len(matched) < 2:
                    return self._table(box), steps, thoughts, None
                prompt = _loop_text(f"LOOP-ASK-{args['about'].upper()}")
                if fallback:
                    prompt += " " + _loop_text("LOOP-ASK-FALLBACK")
                return ae.Answer(KIND, text=prompt + "\n" + "\n".join(f"- {choice}" for choice in matched)), \
                    steps, thoughts, (args["about"], matched)
            try:
                stage = {"find": "LOOP-PROGRESS-FIND", "query": "LOOP-PROGRESS-CALCULATE",
                         "compare": "LOOP-PROGRESS-COMPARE", "trend": "LOOP-PROGRESS-TREND",
                         "breakdown": "LOOP-PROGRESS-BREAKDOWN", "explain": "LOOP-PROGRESS-EXPLAIN",
                         "search_documents": "LOOP-PROGRESS-SEARCH"}[tool]
                self._progress(_loop_text(stage))
                result = self._safe_value(box.run(tool, args), box)
                successful_results[key] = result
                transcript.append({"result": result})
            except lt.ToolError as error:
                if isinstance(error, lt.FinalRefusal):
                    return error.answer, steps, thoughts, None
                if error.why == lt.WHY_FUTURE_PERIOD:
                    try:
                        spec = box._spec(args)  # noqa: SLF001
                        filters = box._filters(args.get("filters"))  # noqa: SLF001
                        latest = box._latest_period(spec, filters, lt.DAY)  # noqa: SLF001
                        text = _loop_text("LOOP-FUTURE-PERIOD").format(period=latest.phrase())
                    except lt.ToolError:
                        text = _loop_text("LOOP-FUTURE-PERIOD-UNKNOWN")
                    return ae.Answer(KIND, text=text), steps, thoughts, None
                if error.why == pg.MSG_DENIED:
                    return self._access_denied(), steps, thoughts, None
                transcript.append({"error": self._safe_text(self._tool_error(question, box, tool, args, error), box)})
            except lt.BudgetSpent:
                return self._limit(box, _LIMIT_QUERIES), steps, thoughts, None
            except lt.DeadlineSpent:
                return self._limit(box, _LIMIT_TIME), steps, thoughts, None
        return self._limit(box, _LIMIT_STEPS), steps, thoughts, None

    @staticmethod
    def _inline_catalogue(box: lt.Toolbox, limit: int | None) -> dict[str, Any] | None:
        if limit is None or limit <= 0:
            return None
        measures = [{"id": box.public_id("measure", metric.metric_id), "name": box.e._clean(metric.name or metric.metric_id)}  # noqa: SLF001
                    for metric in box.cat.metrics if box._visible(metric)]  # noqa: SLF001
        dimensions = []
        for dimension in box.cat.model.dimensions:
            try:
                box._dimension(dimension.id)  # noqa: SLF001
            except lt.ToolError:
                continue
            members = [box.e._clean(member) for dim_id, member in box.s.members  # noqa: SLF001
                       if dim_id == dimension.id and box.e._clean(member) == member]  # noqa: SLF001
            dimensions.append({"id": box.public_id("dimension", dimension.id), "members": members})
        periods = [_loop_text(key) for key in ("LOOP-PERIOD-TODAY", "LOOP-PERIOD-YESTERDAY", "LOOP-PERIOD-THIS-WEEK",
                                                "LOOP-PERIOD-LAST-WEEK", "LOOP-PERIOD-THIS-MONTH", "LOOP-PERIOD-LAST-MONTH",
                                                "LOOP-PERIOD-LATEST", "LOOP-PERIOD-LATEST-MONTH")]
        total = len(measures) + len(dimensions) + sum(len(item["members"]) for item in dimensions) + len(periods)
        if total > limit:
            return None
        return {"measures": measures, "groups": dimensions, "periods": periods}

    @staticmethod
    def _ask_choices(box: lt.Toolbox, about: str, question: str, limit: int | None) -> tuple[tuple[str, ...], bool]:
        def overlaps(candidate: str) -> bool:
            question_words = set(language.rest_of(question, words=(), signs=()).words)
            candidate_words = set(language.rest_of(candidate, words=(), signs=()).words)
            return bool(question_words & candidate_words)

        if about == "measure":
            visible = [metric for metric in box.cat.metrics if box._visible(metric)]  # noqa: SLF001
            matched = [metric for metric in visible if any(overlaps(name) for name in (metric.name, *metric.aliases))]
            fallback = not bool(matched)
            choices = [box.e._clean(metric.name or metric.metric_id) for metric in (matched or visible)]  # noqa: SLF001
        elif about == "group":
            available: list[tuple[mg.Dimension, str]] = []
            for dimension in box.cat.model.dimensions:
                try:
                    box._dimension(dimension.id)  # noqa: SLF001
                except lt.ToolError:
                    continue
                available.extend((dimension, member) for dim_id, member in box.s.members if dim_id == dimension.id)
            matched = [(dimension, member) for dimension, member in available
                       if language.phrase_spans(question, [dimension.id, *box.cat.dimension_aliases.get(dimension.id, ())])]
            fallback = not bool(matched)
            choices = [box.e._clean(f"{dimension.id}: {member}") for dimension, member in (matched or available)]  # noqa: SLF001
        else:
            available = [_loop_text(key) for key in ("LOOP-PERIOD-TODAY", "LOOP-PERIOD-YESTERDAY",
                                                       "LOOP-PERIOD-THIS-WEEK", "LOOP-PERIOD-LAST-WEEK",
                                                       "LOOP-PERIOD-THIS-MONTH", "LOOP-PERIOD-LAST-MONTH",
                                                       "LOOP-PERIOD-LATEST", "LOOP-PERIOD-LATEST-MONTH")]
            choices = [period for period in available if language.phrase_spans(question, [period])]
            fallback = not bool(choices)
            if fallback:
                choices = available
        # a choice is a button: none whose click would be refused, decided before the list is cut, shown or kept
        choices = [c for c in choices if not box.e._click_refuses(c, box.s.principal_id)]  # noqa: SLF001
        unique = tuple(dict.fromkeys(choices)) if limit is None else tuple(dict.fromkeys(choices))[:limit]
        return unique, fallback

    @staticmethod
    def _ask_resolved(box: lt.Toolbox, about: str, question: str, choices: Sequence[str], fallback: bool,
                      written_period: bool = False) -> str:
        if about == "period" and (written_period or language.phrase_spans(question, choices) or av._days(question)):  # noqa: SLF001
            return _loop_text("LOOP-ASK-RESOLVED-PERIOD")
        if about == "measure" and not fallback and len(choices) == 1:
            return choices[0]
        if about == "group":
            available = [member for _, member in box.s.members]
            found = [member for member in available if language.phrase_spans(question, [member])]
            if len(found) == 1:
                return found[0]
            words = language.load()
            scope_words = (*words.all_scope_words, _loop_text("LOOP-WORD-ALL"), _loop_text("LOOP-WORD-EVERY"))
            dimensions = [dimension for dimension in box.cat.model.dimensions
                          if language.phrase_spans(question, [
                              form for name in (dimension.id, *box.cat.dimension_aliases.get(dimension.id, ()))
                              for form in (name, f"{name}s")])]  # "all sites" names the dimension too
            if language.phrase_spans(question, scope_words) and dimensions:
                return _loop_text("LOOP-ASK-RESOLVED-ALL")
        return ""

    def _visible_names(self, box: lt.Toolbox) -> list[str]:
        """Names this user may see: a time word inside one of them is not a time."""
        names = [self.e._clean(metric.name or metric.metric_id) for metric in box.cat.metrics if box._visible(metric)]  # noqa: SLF001
        names.extend(d.id for d in box.cat.model.dimensions if self.e._clean(d.id) == d.id)  # noqa: SLF001
        names.extend(alias for dimension in box.cat.model.dimensions for alias in box.cat.dimension_aliases.get(dimension.id, ())
                     if self.e._clean(alias) == alias)  # noqa: SLF001
        names.extend(member for _, member in box.s.members)
        return names

    def _future_refusal(self, question: str, box: lt.Toolbox) -> ae.Answer:
        choices, fallback = self._ask_choices(box, "measure", question, None)
        if not fallback and choices:
            for metric in box.cat.metrics:
                if box._visible(metric) and self.e._clean(metric.name or metric.metric_id) == choices[0]:  # noqa: SLF001
                    try:
                        period = box._latest_period(metric, (), lt.DAY)  # noqa: SLF001
                        return ae.Answer(KIND, text=_loop_text("LOOP-FUTURE-PERIOD").format(period=period.phrase()))
                    except lt.ToolError:
                        break
        return ae.Answer(KIND, text=_loop_text("LOOP-FUTURE-PERIOD-UNKNOWN"))

    def _tool_error(self, question: str, box: lt.Toolbox, tool: str, args: Mapping[str, Any], error: lt.ToolError) -> str:
        """Give the model a permitted correction form for ambiguous member mistakes."""
        if error.why != lt.WHY_UNKNOWN_MEMBER:
            return error.text
        filters = args.get("filters")
        members = [item.get("member") for item in filters if isinstance(item, Mapping)] if isinstance(filters, list) else []
        visible_measure = args.get("measure")
        all_scope_words = (*language.load().all_scope_words, _loop_text("LOOP-WORD-ALL"), _loop_text("LOOP-WORD-EVERY"))
        if any(isinstance(member, str) and language.phrase_spans(member, all_scope_words) for member in members):
            accepted = {"tool": "query", "args": {"measure": visible_measure, "period": args.get("period")}}
            return f"{error.text} {_loop_text('LOOP-ASK-ALL-CORRECTION').format(form=lt.dumps(accepted))}"
        for member in members:
            if not isinstance(member, str):
                continue
            try:
                dimension = box._dimension(member)  # noqa: SLF001 - only a currently visible dimension is suggested
            except lt.ToolError:
                continue
            dimension_names = (dimension.id, *box.cat.dimension_aliases.get(dimension.id, ()))
            grouping_phrases = [f"{word} {name}" for word in language.load().grouping_words for name in dimension_names]
            if language.phrase_spans(question, grouping_phrases):
                accepted = {"tool": "breakdown", "args": {"measure": visible_measure, "period": args.get("period"),
                                                               "dimension": dimension.id}}
                return f"{error.text} {_loop_text('LOOP-ASK-BREAKDOWN-CORRECTION').format(dimension=dimension.id, form=lt.dumps(accepted))}"
        day_spellings = [spelling for unit, spellings in language.load().time_units.items()
                         if unit.startswith(lt.DAY) or lt.DAY in spellings for spelling in spellings]
        daily_phrases = [f"{grouping} {unit}" for grouping in language.load().grouping_words for unit in day_spellings]
        if language.phrase_spans(question, daily_phrases):
            accepted = {"tool": "trend", "args": {"measure": visible_measure, "period": args.get("period"), "unit": lt.DAY}}
            return f"{error.text} {_loop_text('LOOP-ASK-TREND-CORRECTION').format(form=lt.dumps(accepted))}"
        return error.text

    @staticmethod
    def _access_denied() -> ae.Answer:
        return ae.Answer(KIND, message_id=pg.MSG_DENIED, message=_loop_text("LOOP-ACCESS-DENIED"))

    def _needs_documents(self, question: str, box: lt.Toolbox) -> bool:
        """LOOP-SPEC 6: a question that asks for a reason, documents connected, none searched yet."""
        return bool(_has(language.loop_words().cause_question, question)) and not box.s.searched and box.has_documents()

    # ---- honest endings ---------------------------------------------------------------------------------------------------

    def _lines(self, box: lt.Toolbox) -> list[str]:
        """Every released cell as a code-authored sentence, each checked by the existing verifier."""
        lines: list[str] = []
        shown_notes: set[str] = set()
        changes = [cell for cell in box.s.cells.values() if cell.kind == lt.KIND_DIFFERENCE and cell.state == lt.VALUE]
        for cell in box.s.cells.values():
            if not self._cell_ok(cell, box):
                continue
            if cell.kind == lt.KIND_DIFFERENCE and cell.state == lt.VALUE:
                _cells, rendered = self._render_change(cell.ref, box)
                lines.append(rendered)
                self._append_notes(lines, box, _cells, shown_notes)
            else:
                if cell.state == lt.VALUE and any(change.group == cell.group and change.measure_id == cell.measure_id
                                                  and cell.period in (change.period, change.compare) for change in changes):
                    continue
                lines.append(self._render_cell(cell, box))
                self._append_notes(lines, box, (cell,), shown_notes)
        return lines

    @staticmethod
    def _append_notes(lines: list[str], box: lt.Toolbox, cells: Sequence[lt.Cell], shown: set[str]) -> None:
        references = {cell.ref for cell in cells}
        for result, (note_refs, note) in box.s.result_notes.items():
            if result not in shown and references.intersection(note_refs):
                lines.append(note)
                shown.add(result)

    def _finish_options(self, box: lt.Toolbox) -> list[dict[str, str]]:
        options = [{"type": "figure", "ref": cell.ref} for cell in box.s.cells.values() if cell.kind == lt.KIND_VALUE]
        options.extend({"type": "change", "ref": cell.ref} for cell in box.s.cells.values()
                       if cell.kind == lt.KIND_DIFFERENCE and cell.state == lt.VALUE)
        for result, kind in box.s.result_kinds.items():
            if kind in ("breakdown", "trend"):
                gaps = box.s.result_group_totals.get(result, 0) is not None and any(
                    cell.group == result and cell.state in (lt.NO_DATA, lt.NOT_DEFINED) for cell in box.s.cells.values())
                if box.s.result_complete.get(result, True) or gaps:
                    options.extend(({"type": "ranking", "result": result, "which": "highest"},
                                    {"type": "ranking", "result": result, "which": "lowest"}))
                options.append({"type": "table", "result": result})
        options.extend({"type": "source", "passage": passage} for passage in box.s.passages)
        return options

    def _shaped(self, question: str, blocks: Sequence[Mapping[str, str]], box: lt.Toolbox) -> Sequence[Mapping[str, str]]:
        """The answer has the form the question asks for, whatever blocks the model chose: a course over more than two days is
        every day with start, end and direction; "highest"/"lowest" is the ranking sentence; "per group" is the whole list.
        Code reads what is missing itself; when it can not, the model's blocks stay."""
        try:
            return self._group_shape(question, self._course_shape(question, blocks, box), box)
        except (lt.ToolError, lt.BudgetSpent, lt.DeadlineSpent):
            return blocks

    @staticmethod
    def _block_cell(block: Mapping[str, str], box: lt.Toolbox) -> lt.Cell | None:
        if block.get("type") in ("figure", "change"):
            return box.s.cells.get(block.get("ref", ""))
        if block.get("type") in ("ranking", "table"):
            group = block.get("result", "")
            return next((cell for cell in box.s.cells.values() if group and cell.group == group), None)
        return None

    def _course_shape(self, question: str, blocks: Sequence[Mapping[str, str]],
                      box: lt.Toolbox) -> Sequence[Mapping[str, str]]:
        words = [word.strip() for word in _loop_text("LOOP-COURSE-WORDS").split(";")]
        if not language.phrase_spans(question, words):
            return blocks
        asked = next((period for period, is_range in self._asked_periods(question, box) if is_range and period.days() >= loop_setting_values.get(
            self.e._service, "course_min_days")), None)  # noqa: SLF001
        cells = [cell for cell in (self._block_cell(block, box) for block in blocks) if cell is not None]
        if asked is None or len({(cell.measure_id, cell.filters) for cell in cells}) != 1:
            return blocks  # several measures or groups: the model's own choice stays
        measure, filters = cells[0].measure_id, cells[0].filters
        days = [(point.start, point.end) for point in lt.buckets(asked, lt.DAY, box.s.week_start)]

        def over(name: str) -> list[lt.Cell]:
            return [cell for cell in box.s.cells.values() if cell.group == name and cell.kind == lt.KIND_VALUE]

        group = next((name for name, kind in box.s.result_kinds.items() if kind == "trend"
                      and [cell.period.bounds for cell in over(name)] == days
                      and (over(name)[0].measure_id, over(name)[0].filters) == (measure, filters)), "")
        if not group:  # not read yet
            group, last = "c1", asked.end - dt.timedelta(days=1)
            box.trend({"measure": box.public_id("measure", measure), "unit": lt.DAY,
                       "period": f"{asked.start.isoformat()}..{last.isoformat()}",
                       "filters": [{"dimension": box.public_id("dimension", d), "member": m} for d, m in filters]}, group)
        change = box.difference(group)
        return [*([{"type": "change", "ref": change.ref}] if change is not None else []), {"type": "table", "result": group},
                *(block for block in blocks if self._block_cell(block, box) is None)]

    def _group_shape(self, question: str, blocks: Sequence[Mapping[str, str]],
                     box: lt.Toolbox) -> Sequence[Mapping[str, str]]:
        lang, words = language.load(), language.loop_words()
        plain = language.blank(question, language.phrase_spans(question, lang.latest_only_words)).casefold()  # "most recent"
        which = [name for name, terms in (("highest", words.highest), ("lowest", words.lowest)) if _has(terms, plain)]
        if _has(words.increase + words.decrease, plain):
            which = []  # "which rose most" is not the highest value
        named: dict[str, list[str]] = {}
        for dimension in box.cat.model.dimensions:
            forms = [form for name in (dimension.id, *box.cat.dimension_aliases.get(dimension.id, ()))
                     for form in (name, f"{name}s")]
            if language.phrase_spans(question, forms):
                named[dimension.id] = forms
        listing = not which and lang.asks_for_breakdown(question, [form for forms in named.values() for form in forms])
        if not which and not listing:
            return blocks
        group = ""
        for block in blocks:
            cell = self._block_cell(block, box)
            if cell is not None and cell.group in box.s.result_kinds:
                group = cell.group
        if not group and len(named) == 1:
            group = self._own_breakdown(next(iter(named)), blocks, box)
        rows = [cell for cell in box.s.cells.values() if group and cell.group == group and cell.kind == lt.KIND_VALUE]
        if not rows:
            return blocks
        dimension = ""
        if box.s.result_kinds[group] == "breakdown":
            dimension = rows[0].filters[-1][0]
            asked_members = [m for d, m in box.s.members if d == dimension and language.phrase_spans(question, [m])]
            if dimension not in named or len(asked_members) > 1:
                return blocks  # another group than the one asked, or a choice among named members
        elif not language.phrase_spans(question, [f for unit in lang.relative_units for f in (unit, f"{unit}s")]):
            return blocks
        if which:
            try:
                for name in which:
                    self._render_ranking(group, name, box)
            except _Bounce:
                return blocks

        def replaced(block: Mapping[str, str]) -> bool:
            cell = self._block_cell(block, box)
            if cell is None:
                return False
            if cell.group == group:
                return True
            rest = tuple(pair for pair in cell.filters if pair[0] != dimension)
            return block.get("type") == "figure" and len(rest) < len(cell.filters) and any(
                row.measure_id == cell.measure_id and row.period == cell.period
                and tuple(pair for pair in row.filters if pair[0] != dimension) == rest for row in rows)

        table = listing or any(block.get("type") == "table" and block.get("result") == group for block in blocks)
        return [*({"type": "ranking", "result": group, "which": name} for name in which),
                *([{"type": "table", "result": group}] if table else []),
                *(block for block in blocks if not replaced(block))]

    def _own_breakdown(self, dimension: str, blocks: Sequence[Mapping[str, str]], box: lt.Toolbox) -> str:
        """The model showed single figures where the question asks over a group: the breakdown of the same measure and period."""
        cells = [cell for cell in (self._block_cell(block, box) for block in blocks
                                   if block.get("type") == "figure") if cell is not None]
        bases = {(cell.measure_id, cell.period, tuple(p for p in cell.filters if p[0] != dimension)) for cell in cells}
        if len(bases) != 1:
            return ""
        measure, period, filters = next(iter(bases))
        if period.bounds is None:
            return ""
        last = period.end - dt.timedelta(days=1)
        box.breakdown({"measure": box.public_id("measure", measure), "dimension": box.public_id("dimension", dimension),
                       "period": period.start.isoformat() if last == period.start
                       else f"{period.start.isoformat()}..{last.isoformat()}",
                       "filters": [{"dimension": box.public_id("dimension", d), "member": m} for d, m in filters]}, "c3")
        return "c3"

    def _gap_names(self, names: Sequence[str]) -> str:
        limit = loop_setting_values.get(self.e._service, "gap_names_max")  # noqa: SLF001
        shown = ", ".join(names[:limit])
        return _loop_text("LOOP-BLOCK-GAP-MORE").format(names=shown, count=len(names) - limit) if len(names) > limit else shown

    def _gap_lines(self, box: lt.Toolbox, used: Sequence[lt.Cell]) -> list[str]:
        """A "latest/now" figure (or a bare 0) on a day without data for some groups says which: no data, not defined and zero
        stay apart."""
        latest = language.load().asks_for_latest(box.s.question)
        lines: list[str] = []
        shown = {pair for cell in used for pair in cell.filters}
        for cell in used:
            if cell.kind != lt.KIND_VALUE or cell.group in box.s.result_kinds or cell.state == lt.MASKED \
                    or not (latest or cell.period.latest or (cell.state == lt.VALUE and cell.raw == 0)):
                continue
            try:
                gaps = box.members_without_data(cell)
            except (lt.ToolError, lt.BudgetSpent, lt.DeadlineSpent):
                continue
            for dimension, empty, undefined in gaps:
                for key, members in (("LOOP-BLOCK-GAP-NO-DATA", empty), ("LOOP-BLOCK-GAP-NOT-DEFINED", undefined)):
                    names = [f"{dimension} {m}" for m in members if (dimension, m) not in shown]
                    if names:
                        lines.append(_loop_text(key).format(period=cell.period.phrase(), names=self._gap_names(names)))
        return list(dict.fromkeys(lines))

    def _question_mismatch(self, question: str, blocks: Sequence[Mapping[str, str]],
                           box: lt.Toolbox) -> tuple[str, str] | None:
        shown: list[lt.Cell] = []
        for block in blocks:
            kind, reference = block.get("type"), block.get("ref", block.get("result", ""))
            if kind == "figure":
                cell = box.s.cells.get(reference)
                if cell is not None:
                    shown.append(cell)
            elif kind == "change":
                change = box.s.cells.get(reference)
                if change is not None:
                    shown.extend(cell for cell in box.s.cells.values()
                                 if cell.group == change.group and cell.measure_id == change.measure_id
                                 and cell.kind == lt.KIND_VALUE and cell.period in (change.period, change.compare))
            elif kind in ("ranking", "table"):
                refs = box.s.result_groups.get(reference, ())
                shown.extend(box.s.cells[item] for item in refs if item in box.s.cells)
                total_ref = f"{reference}.total"
                if total_ref in box.s.cells:
                    shown.append(box.s.cells[total_ref])
        if not shown:
            return None
        shown_measures = {cell.measure_id for cell in shown}
        visible_metrics = [metric for metric in box.cat.metrics if box._visible(metric)]  # noqa: SLF001
        dimensions = [dimension.id for dimension in box.cat.model.dimensions
                      if self.e._clean(dimension.id) == dimension.id]  # noqa: SLF001
        route = ar.route(question, metrics=visible_metrics, parameters=box.cat.parameters, identifiers=(),
                         settings=ar.RouterSettings.from_config(self.e._config), dimensions=dimensions)  # noqa: SLF001
        for metric_id in route.metrics:
            if metric_id not in shown_measures:
                metric = next((item for item in visible_metrics if item.metric_id == metric_id), None)
                asked = self.e._clean((metric.name or metric.metric_id) if metric else metric_id)  # noqa: SLF001
                shown_label = self.e._clean(shown[0].label)  # noqa: SLF001
                return asked, shown_label
        shown_groups = {member for cell in shown for _, member in cell.filters}
        for dimension, member in box.s.members:
            if language.phrase_spans(question, [member]) and member not in shown_groups:
                return self.e._clean(member), ", ".join(dict.fromkeys(self.e._clean(v) for c in shown for _, v in c.filters)) or \
                    _loop_text("LOOP-BLOCK-ALL-DATA-GENERIC")  # noqa: SLF001
        asked_days = av._days(question)  # noqa: SLF001
        shown_periods = [period for cell in shown for period in (cell.period, cell.compare) if period is not None]
        shown_text = ", ".join(dict.fromkeys(self._bare_period(period) for period in shown_periods))
        for raw_day in asked_days:
            try:
                asked_day = dt.date.fromisoformat(raw_day)
            except ValueError:
                continue
            if not any(period.start <= asked_day < period.end for period in shown_periods
                       if period.start is not None and period.end is not None):
                day = lt.Period(asked_day, asked_day + dt.timedelta(days=1), lt.DAY)
                return self._bare_period(day), shown_text
        for asked_period, is_range in self._asked_periods(question, box):
            if not self._period_shown(asked_period, is_range, shown_periods):
                return self._bare_period(asked_period), shown_text
        visible_metric = next((metric for metric in visible_metrics if metric.metric_id in shown_measures), None)
        if visible_metric is not None:
            for phrase in language.load().relative_words:
                if not language.phrase_spans(question, [phrase]):
                    continue
                try:
                    asked_period = box._period(phrase, visible_metric)  # noqa: SLF001
                except (lt.ToolError, lt.BudgetSpent, lt.DeadlineSpent):
                    continue
                if not any(period.bounds == asked_period.bounds for period in shown_periods):
                    return phrase, shown_text
        return None

    @staticmethod
    def _bare_period(period: lt.Period) -> str:
        """The period without its leading "on" / "in" / "from", to stand after "for" and "about"."""
        return period.phrase().split(" ", 1)[-1]

    @staticmethod
    def _period_shown(asked: lt.Period, is_range: bool, shown: Sequence[lt.Period]) -> bool:
        """A day: inside a shown period. A range: shown itself, or from its first to its last day (compare, trend). A month,
        quarter or year: shown itself, or covered day for day by the shown parts."""
        bounded = {period.bounds for period in shown if period.bounds is not None}
        start, end = asked.start, asked.end
        if asked.unit == lt.DAY:
            return any(first <= start and end <= last for first, last in bounded)
        inside = [(first, last) for first, last in bounded if start <= first and last <= end]
        if not inside:
            return False
        if is_range:
            return min(first for first, _ in inside) == start and max(last for _, last in inside) == end
        return (start, end) in inside or sum((last - first).days for first, last in inside) == asked.days()

    def _asked_periods(self, question: str, box: lt.Toolbox) -> list[tuple[lt.Period, bool]]:
        """(period, is a range) as the question states it: written days here, everything else by the reader of the calculated
        path (ISO days, year-month, month name, year, range), quarters (q1 to q4) and the named weeks, months and years."""
        lang, today = language.load(), box.s.today
        names = [name for metric in box.cat.metrics for name in (metric.name, *metric.aliases) if name]
        names += [member for _, member in box.s.members]
        text = language.blank(question, language.phrase_spans(question, names))
        out: list[tuple[lt.Period, bool]] = []
        for phrase, (unit, _back) in lt._named_periods().items():  # noqa: SLF001
            if unit != lt.DAY and language.phrase_spans(text, [phrase]):
                out.append((lt.resolve_period(phrase, today, box.s.week_start), False))
        quarter_months = len(lang.months) // len(_QUARTERS)
        quarter_re = re.compile(rf"\b({lang.alternatives(_QUARTERS)})\b(?:\s+(\d{{4}}))?", re.IGNORECASE)
        quarters = list(quarter_re.finditer(text))
        for match in quarters:
            month = _QUARTERS.index(match.group(1).casefold()) * quarter_months + 1
            year = int(match.group(2)) if match.group(2) else today.year - (dt.date(today.year, month, 1) > today)
            start = dt.date(year, month, 1)
            out.append((lt.Period(start, lt._month_start(start, -quarter_months), lt.RANGE), False))  # noqa: SLF001
        text = language.blank(text, [match.span() for match in quarters])
        plain = [month for month in lang.months if month not in lang.months_capitalised_only]
        capital = [month.capitalize() for month in lang.months if month in lang.months_capitalised_only]
        month_name = rf"(?:(?i:{lang.alternatives(plain)})|{lang.alternatives(capital)})"
        closers = lang.alternatives(word for words in lang.range_words.values() for word in words)
        written = re.compile(
            rf"(?<![\w.-])(?:(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{month_name})\b(?:,?\s+(?P<year>\d{{4}}))?"
            rf"|(?P<month2>{month_name})\s+(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?(?![\w-])(?:,?\s+(?P<year2>\d{{4}}))?"
            rf"|(?P<first>\d{{1,2}})(?=\s+(?i:{closers})\s+\d{{1,2}}\s+{month_name}\b))")
        found = list(written.finditer(text))
        days: list[tuple[dt.date, tuple[int, int]]] = []
        month_of = year_of = None
        for match in reversed(found):  # a bare first day ("1 to 3 December") takes month and year of the day after it
            number = match.group("day") or match.group("day2") or match.group("first")
            name = match.group("month") or match.group("month2")
            if name:
                month_of = lang.months.index(name.casefold()) + 1
                stated = match.group("year") or match.group("year2")
                year_of = int(stated) if stated else year_of or today.year - (month_of > today.month)
            try:
                days.append((dt.date(year_of, month_of, int(number)), match.span()))
            except (TypeError, ValueError):
                continue
        days.reverse()
        one = dt.timedelta(days=1)
        if len(days) == 2 and self.e._range_form(text, days[0][1], days[1][1]) and days[0][0] <= days[1][0]:  # noqa: SLF001
            out.append((lt.Period(days[0][0], days[1][0] + one, lt.RANGE), True))
        else:
            out.extend((lt.Period(day, day + one, lt.DAY), False) for day, _span in days)
        rest = language.blank(text, [match.span() for match in found])
        try:
            bounds, spans = self.e._period_in(rest, KIND)  # noqa: SLF001
        except ae._Stop:  # noqa: SLF001 - two periods or half a range: the reader does not guess, nothing to check
            return out
        if bounds is not None and not days:
            start, end = bounds
            whole_month = start.day == 1 and end == lt._month_start(start, -1)  # noqa: SLF001
            unit = lt.MONTH if whole_month else lt.DAY if end - start == one else lt.RANGE
            out.append((lt.Period(start, end, unit), unit == lt.RANGE and len(spans) > 1))
        return out

    def _limit(self, box: lt.Toolbox, which: str) -> ae.Answer:
        lines = self._lines(box)
        message = _message(MSG_LIMIT if lines else MSG_LIMIT_NONE, limit=self.e._service.setting_label(which))  # noqa: SLF001
        return self._data_answer(box, "\n".join(lines), list(box.s.cells.values()), message_id=MSG_LIMIT, message=message)

    def _stopped(self, box: lt.Toolbox) -> ae.Answer:
        lines = self._lines(box)
        return self._data_answer(box, "\n".join(lines), list(box.s.cells.values()), message_id=MSG_STOPPED,
                                 message=_message(MSG_STOPPED if lines else MSG_STOPPED_NONE))

    def _refused(self, box: lt.Toolbox) -> ae.Answer:
        return self._data_answer(box, "", [], message_id=MSG_STOPPED, message=_message(MSG_STOPPED_NONE))

    def _table(self, box: lt.Toolbox) -> ae.Answer:
        lines = self._lines(box)
        text = "\n".join([_message(MSG_TABLE), *lines]) if lines else _message(MSG_TABLE_NONE)
        return self._data_answer(box, text, list(box.s.cells.values()))

    # ---- finish -----------------------------------------------------------------------------------------------------------

    def _finish(self, blocks: Sequence[Mapping[str, str]], box: lt.Toolbox) -> ae.Answer:
        lines: list[str] = []
        used: list[lt.Cell] = []
        cited: list[str] = []
        figure_refs: set[str] = set()
        table_results: set[str] = set()
        shown_notes: set[str] = set()
        remarks = 0
        for block in blocks:
            kind = block["type"]
            if kind == "figure":
                cell = self._finish_cell(block["ref"], box)
                if cell.kind != lt.KIND_VALUE:
                    raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
                lines.append(self._render_cell(cell, box))
                used.append(cell)
                figure_refs.add(cell.ref)
                self._append_notes(lines, box, (cell,), shown_notes)
            elif kind == "change":
                changed, text = self._render_change(block["ref"], box)
                lines.append(text)
                used.extend(changed)
                self._append_notes(lines, box, changed, shown_notes)
            elif kind in ("ranking", "table"):
                group = block["result"]
                if group not in box.s.result_kinds:
                    raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
                if kind == "ranking":
                    ranked, text = self._render_ranking(group, block["which"], box)
                    lines.append(text)
                    used.extend(ranked)
                    self._append_notes(lines, box, ranked, shown_notes)
                else:
                    rows = [cell for cell in box.s.cells.values() if cell.group == group and cell.kind == lt.KIND_VALUE]
                    if box.s.result_kinds[group] == "breakdown":
                        rows.extend(cell for cell in box.s.cells.values() if not cell.group and cell.kind == lt.KIND_VALUE
                                    and any(row.measure_id == cell.measure_id and row.period == cell.period for row in rows))
                    if not rows:
                        raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
                    common = tuple(pair for pair in rows[0].filters if all(pair in row.filters for row in rows))
                    lines.append(_loop_text("LOOP-BLOCK-TABLE-HEADER").format(
                        group=self._group_label(replace(rows[0], filters=common), box)))
                    lines.extend(self._render_cell(cell, box) for cell in rows)
                    used.extend(rows)
                    table_results.add(group)
                    self._append_notes(lines, box, rows, shown_notes)
            elif kind == "source":
                passage_id = block["passage"]
                passage = box.s.passages.get(passage_id)
                if passage is None:
                    raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
                quote = self._safe_text(passage, box).replace("\r", " ").replace("\n", " ")
                quote_limit = loop_setting_values.get(self.e._service, "source_quote_max_chars")  # noqa: SLF001
                if len(quote) > quote_limit:
                    quote = quote[:quote_limit].rstrip() + _loop_text("LOOP-BLOCK-QUOTE-ELLIPSIS")
                safe_quote = self._quoted_text(quote)
                title = self._safe_text(box.s.passage_titles.get(passage_id, passage_id), box)
                lines.append(_loop_text("LOOP-BLOCK-SOURCE").format(title=self._quoted_text(title), quote=safe_quote))
                cited.append(passage_id)
            elif kind == "remark":
                if remarks >= loop_setting_values.get(self.e._service, "remarks_max"):  # noqa: SLF001
                    continue
                remark = block["text"].strip()
                if not self._remark_ok(remark, box):
                    continue
                lines.append(remark)
                remarks += 1
        used_refs = {cell.ref for cell in used}
        coverage: dict[str, set[str]] = {}
        for cell in used:
            if cell.ref in figure_refs and cell.group in box.s.result_groups:
                coverage.setdefault(cell.group, set()).add(cell.ref)
        for result, shown_refs in coverage.items():
            total = box.s.result_group_totals.get(result)
            if total is None:
                lines.append(_loop_text("LOOP-BLOCK-GROUPS-SHOWN-UNKNOWN"))
            else:
                lines.append(_loop_text("LOOP-BLOCK-GROUPS-SHOWN").format(shown=len(shown_refs), total=total))
        for result in (r for r in table_results if box.s.result_kinds[r] == "breakdown"):  # days are no "groups"
            total = box.s.result_group_totals.get(result)
            shown = len(box.s.result_groups.get(result, ()))
            if total is None:
                lines.append(_loop_text("LOOP-BLOCK-GROUPS-SHOWN-UNKNOWN"))
            elif shown < total:
                lines.append(_loop_text("LOOP-BLOCK-GROUPS-SHOWN").format(shown=shown, total=total))
        if not used and not cited:
            return self._stopped(box)
        if any(not self._cell_ok(cell, box) for cell in used):
            return self._table(box)
        return self._data_answer(box, "\n".join(lines), used, cited=cited)

    def _finish_cell(self, reference: str, box: lt.Toolbox) -> lt.Cell:
        cell = box.s.cells.get(reference)
        if cell is None:
            raise _Bounce(_message(MSG_UNKNOWN_REF, ref=reference))
        return cell

    def _group_label(self, cell: lt.Cell, box: lt.Toolbox) -> str:
        if cell.filters:
            return ", ".join(f"{dimension} {member}" for dimension, member in cell.filters)
        return _loop_text("LOOP-BLOCK-ALL-DATA-GENERIC")

    def _render_cell(self, cell: lt.Cell, box: lt.Toolbox) -> str:
        fields = {"measure": cell.label, "group": self._group_label(cell, box), "period": cell.period.phrase(),
                  "value": cell.value_text(self._settings)}
        key = {lt.VALUE: "LOOP-BLOCK-VALUE", lt.NO_DATA: "LOOP-BLOCK-NO-DATA",
               lt.NOT_DEFINED: "LOOP-BLOCK-NOT-DEFINED", lt.MASKED: "LOOP-BLOCK-MASKED"}.get(cell.state)
        if key is None:
            raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
        rendered = _loop_text(key).format(**fields)
        if self._row_limited(box, (cell,)):
            rendered += " " + _loop_text("LOOP-BLOCK-ROW-LIMIT")
        return rendered

    def _render_change(self, reference: str, box: lt.Toolbox) -> tuple[list[lt.Cell], str]:
        change = self._finish_cell(reference, box)
        siblings = [cell for cell in box.s.cells.values() if cell.group == change.group and cell.kind == lt.KIND_VALUE
                    and cell.measure_id == change.measure_id]
        before = next((cell for cell in siblings if cell.period == change.compare), None)
        after = next((cell for cell in siblings if cell.period == change.period), None)
        if change.kind != lt.KIND_DIFFERENCE or before is None or after is None or before.state != lt.VALUE or after.state != lt.VALUE:
            raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
        delta = lt.as_decimal(after.raw) - lt.as_decimal(before.raw)
        sign_key = "UP" if delta > 0 else "DOWN" if delta < 0 else "SAME"
        shown_delta = av._shown(replace(change.claim(), raw_value=abs(delta)), self._settings)  # noqa: SLF001
        if after.value_text(self._settings).endswith("%"):
            point_value = lt.as_decimal(shown_delta.removesuffix("%")).normalize()
            shown_delta = f"{point_value:f} " + _loop_text("LOOP-UNIT-PERCENTAGE-POINTS")
        elif lt.counts_things(change.unit):
            shown_delta = f"{lt.as_decimal(shown_delta).normalize():f}"
            shown_delta += av._unit_word(change.unit)  # noqa: SLF001
        else:
            shown_delta += av._unit_word(change.unit)  # noqa: SLF001
        text = _loop_text(f"LOOP-BLOCK-CHANGE-{sign_key}").format(
            measure=after.label, group=self._group_label(after, box), before=before.value_text(self._settings),
            after=after.value_text(self._settings), before_period=before.period.phrase(), after_period=after.period.phrase(),
            delta=shown_delta)
        if self._row_limited(box, (before, after, change)):
            text += " " + _loop_text("LOOP-BLOCK-ROW-LIMIT")
        return [before, after, change], text

    def _render_ranking(self, group: str, which: str, box: lt.Toolbox) -> tuple[list[lt.Cell], str]:
        values = [cell for cell in box.s.cells.values() if cell.group == group and cell.kind == lt.KIND_VALUE and cell.state == lt.VALUE]
        if box.s.result_kinds[group] not in ("breakdown", "trend") or not values:
            raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
        target = (max if which == "highest" else min)(lt.as_decimal(cell.raw) for cell in values)
        winners = [cell for cell in values if lt.as_decimal(cell.raw) == target]
        if box.s.result_kinds[group] == "trend":
            names = ", ".join(_loop_text("LOOP-BLOCK-TREND-POINT").format(
                period=cell.period.phrase(), group=self._group_label(cell, box)) for cell in winners)
        else:
            names = ", ".join(self._group_label(cell, box) for cell in winners)
        parts = [cell for cell in box.s.cells.values() if cell.group == group and cell.kind == lt.KIND_VALUE]
        missing = [cell for cell in parts if cell.state in (lt.NO_DATA, lt.NOT_DEFINED)]
        if any(cell.state == lt.MASKED for cell in parts) or box.s.result_group_totals.get(group, 0) is None \
                or (not box.s.result_complete.get(group, True) and not missing) or self._row_limited(box, values):
            raise _Bounce(_loop_text("LOOP-BLOCK-WRONG-REFERENCE"))
        period = winners[0].period.phrase()
        if box.s.result_kinds[group] == "trend":
            starts = [cell.period.start for cell in values if cell.period.start]
            ends = [cell.period.end for cell in values if cell.period.end]
            if starts and ends:
                period = lt.Period(min(starts), max(ends), lt.RANGE).phrase()
        text = _loop_text("LOOP-BLOCK-RANKING").format(which=which, measure=winners[0].label, period=period,
                                                          members=names, value=winners[0].value_text(self._settings))
        trend = box.s.result_kinds[group] == "trend"
        for state, suffix in ((lt.NO_DATA, "NO-DATA"), (lt.NOT_DEFINED, "NOT-DEFINED")):
            gone = [self._bare_period(cell.period) if trend else self._group_label(cell, box)
                    for cell in missing if cell.state == state]
            if gone:
                key = f"LOOP-BLOCK-GAP-{'POINTS-' if trend else ''}{suffix}"
                text += " " + _loop_text(key).format(period=period, names=self._gap_names(gone))
        return values, text

    def _remark_ok(self, remark: str, box: lt.Toolbox) -> bool:
        if not remark or len(remark) > language.load().max_length:
            return False
        known_values = ({value for _, value in box.s.members} | {metric.name for metric in box.cat.metrics if metric.name} |
                        {alias for metric in box.cat.metrics for alias in metric.aliases} |
                        {cell.label for cell in box.s.cells.values()})
        for dimension in box.cat.model.dimensions:
            try:
                box._dimension(dimension.id)  # noqa: SLF001
            except lt.ToolError:
                continue
            known_values.update((dimension.id, *box.cat.dimension_aliases.get(dimension.id, ())))
        known = tuple(known_values)
        if _says_one_of(remark, box.s.few_values):
            return False
        check = av.verify(remark, [], settings=self._settings, sensitive=self.e._sensitive,  # noqa: SLF001
                          restricted_values=box.s.restricted_names, known_values=known, clock=self.e._clock)  # noqa: SLF001
        words = language.loop_words()
        relative = language.load().relative_words + tuple(_loop_text(key) for key in
                                                            ("LOOP-REFERENCE-FIRST", "LOOP-REFERENCE-LATTER",
                                                             "LOOP-REFERENCE-RESPECTIVELY"))
        lang = language.load()
        units = tuple(lang.time_units) + lang.count_nouns + lang.percent_words + tuple(lang.currencies) + \
            tuple(metric.unit for metric in box.cat.metrics) + tuple(cell.unit for cell in box.s.cells.values())
        forbidden_words = words.increase + words.decrease + words.highest + words.lowest + words.cause_claim + words.cause_question
        return check.ok and not _has(words.cause_claim, remark) and not _has(words.highest + words.lowest, remark) \
            and not _has(relative, remark) and not _has(forbidden_words, remark) \
            and not _has(units, remark) and not _has(known, remark)

    def _cell_ok(self, cell: lt.Cell, box: lt.Toolbox) -> bool:
        """The existing verifier on one written figure and its own claim (masked values are shown as released, not checked)."""
        if cell.state == lt.MASKED:
            return True
        applied = [v for _, v in cell.filters]  # "North East" is applied: the "North" inside it is no other group
        known = tuple(v for v in {v for _, v in box.s.members} | {v for c in box.s.cells.values() for _, v in c.filters}
                      if v in applied or not any(language.phrase_spans(other, [v]) for other in applied))
        check = av.verify(cell.core(self._settings), [cell.claim()], settings=self._settings, sensitive=self.e._sensitive,  # noqa: SLF001
                          restricted_values=box.cat.hidden_names, known_values=known, clock=self.e._clock)  # noqa: SLF001
        return check.ok

    # ---- the answer and its release ---------------------------------------------------------------------------------------

    def _data_answer(self, box: lt.Toolbox, text: str, used: Sequence[lt.Cell], *, cited: Sequence[str] = (),
                     message_id: str | None = None, message: str = "") -> ae.Answer:
        lines: list[str] = []
        periods = list(dict.fromkeys([c.period.phrase() for c in used] + [c.compare.phrase() for c in used if c.compare]))
        if periods:
            lines.append(_message(MSG_PERIODS, periods="; ".join(periods), today=box.s.today.isoformat()))
        for label, day in dict.fromkeys((c.label, c.newest) for c in used if c.newest):
            lines.append(_message(MSG_NEWEST, measure=label, day=day))
        if used and not any(c.filters for c in used):
            lines.append(_message(MSG_ALL_ASSUMED))  # LOOP-SPEC 7: no group named = all, stated as an assumption
        used_refs = {cell.ref for cell in used}
        if used and self._row_limited(box, used):
            lines.append(_message(_ROW_LIMITED))
        evidence = tuple(dict.fromkeys([*cited, *(c.certificate for c in used if c.certificate)]))
        text = "\n".join([text, *self._gap_lines(box, used)]) if used else text
        return ae.Answer(KIND, text=text, message_id=message_id, message=message, evidence=evidence, scope=" ".join(lines),
                         row_limited=self._row_limited(box, used) if used else False)

    def _row_limited(self, box: lt.Toolbox, used: Sequence[lt.Cell]) -> bool:
        tables = {table for cell in used for table in cell.tables}
        return any(not pg.lets_every_row(box._row_filter(t)) for t in tables)  # noqa: SLF001

    @staticmethod
    def _with_core_notes(out: ae.Answer, session: lt.ToolSession) -> ae.Answer:
        """onecore O1: the notes and "not today's figure" sentences of THE calculation core stand at the answer, whatever the model
        wrote; an answer that carries figures never leaves without them."""
        if out.message_id is not None:
            return out
        newest = [cell.period.span for cell in session.cells.values() if cell.period.latest and cell.period.span]
        if newest and out.period is None:  # the core's latest rule chose the newest day (as the calculated path sets its period)
            out = replace(out, period=newest[0])
        if not (session.core_notes or session.day_notices):
            return out
        notes = tuple(dict.fromkeys((*out.answer_notes, *session.core_notes)))
        return replace(out, answer_notes=notes, note_texts=ae.note_sentences(notes),
                       day_notice=out.day_notice or (session.day_notices[0] if session.day_notices else ""))

    def _release(self, out: ae.Answer, handoff: Any, session: lt.ToolSession) -> ae.Answer:
        """The same release as the fixed path: recheck (rights and generation unchanged), rights on every resource read, the
        policy-gate release (never cached), masking and hidden names on the text."""
        engine = self.e
        now, before = engine._entry.recheck_before_release(handoff), handoff.authorization  # noqa: SLF001
        if not now.allowed or (now.acl_version, now.effective_role_scope) != (before.acl_version, before.effective_role_scope):
            raise ae._Stop(ae.Answer(KIND, message_id=pg.MSG_CHANGED))  # noqa: SLF001
        resources = tuple(sorted(session.resources))
        if resources:
            if not engine._gate.check(session.principal_id, resources).allowed:  # noqa: SLF001
                raise ae._Stop(self._access_denied())  # noqa: SLF001
            released = pg.release(engine._gate, engine._cache, handoff, resources, out, latest=True, latest_bypasses=True,  # noqa: SLF001
                                  cache_response=False)
            if released.message_id is not None:
                if released.message_id == pg.MSG_DENIED:
                    raise ae._Stop(self._access_denied())  # noqa: SLF001
                raise ae._Stop(ae.Answer(KIND, message_id=released.message_id))  # noqa: SLF001
            out = released.response
        engine._egress.ensure_healthy()  # noqa: SLF001
        hidden = session.restricted_names
        mask = lambda value: engine._gate.mask_output(value, hidden_names=hidden)  # noqa: SLF001
        return replace(out, text=mask(out.text), message=mask(out.message), scope=mask(out.scope),
                       note_texts=tuple(mask(note) for note in out.note_texts), day_notice=mask(out.day_notice),
                       labels=tuple(mask(label) for label in out.labels),
                       evidence=tuple(mask(item) for item in out.evidence),
                       refused_words=tuple(word for word in out.refused_words if not km.find_restricted(word, hidden)),
                       resources=resources, handoff=handoff)  # ai-wire W2: the app's release record compares this identity

    def _thoughts(self, thoughts: Sequence[str], box: lt.Toolbox) -> str:
        """LOOP-SPEC 9: the model's own notes for the fold-out, or "" when hidden by the admin, absent, or holding a hidden name or
        a value the masking would change (then the fold-out is left out, the answer stays)."""
        if self.thinking is None or not self.thinking.show_thoughts:
            return ""
        text = "\n".join(t for t in thoughts if t.strip())
        if not text:
            return ""
        hidden = box.s.restricted_names
        if km.find_restricted(text, hidden) or self.e._gate.mask_output(text, hidden_names=hidden) != text:  # noqa: SLF001
            return ""
        return "" if _says_one_of(text, box.s.few_values) else text  # second line: the model was never given them

    def _restricted_names(self, box: lt.Toolbox) -> tuple[str, ...]:
        restricted = set(box.cat.hidden_names)
        for metric in box.cat.metrics:
            if not box._visible(metric):  # noqa: SLF001
                restricted.update((metric.metric_id, metric.name, *metric.aliases))
        for dimension in box.cat.model.dimensions:
            try:
                box._dimension(dimension.id)  # noqa: SLF001
            except lt.ToolError:
                restricted.update((dimension.id, *box.cat.dimension_aliases.get(dimension.id, ())))
                restricted.update(member for owner, member in box.cat.members if owner == dimension.id)  # its members too
        visible_members = set(box.s.members)
        restricted.update(member for dimension, member in box.cat.members if (dimension, member) not in visible_members)
        return tuple(sorted(name for name in restricted if name))

    @staticmethod
    def _safe_text(text: str, box: lt.Toolbox) -> str:
        return km.redact_restricted(text, box.s.restricted_names, _loop_text("LOOP-BLOCK-UNKNOWN-ITEM"))

    @staticmethod
    def _quoted_text(text: str) -> str:
        """Keep document supplied text inside a plain inline quotation in Markdown output."""
        escaped: list[str] = []
        for char in text.replace("\r", " ").replace("\n", " "):
            if char in '\\`*_[]<>|"':
                escaped.append("\\")
            escaped.append(char)
        return "".join(escaped)

    def _safe_value(self, value: Any, box: lt.Toolbox) -> Any:
        if isinstance(value, str):
            return self._safe_text(value, box)
        if isinstance(value, Mapping):
            safe: dict[str, Any] = {}
            dimension_ids = {dimension.id for dimension in box.cat.model.dimensions}
            for key, item in value.items():
                key_text = str(key)
                if key_text in dimension_ids:
                    safe_key = box.public_id("dimension", key_text)
                else:
                    safe_key = self._safe_text(key_text, box)
                if key_text in ("measure", "dimension") and isinstance(item, str):
                    safe[safe_key] = box.public_id(key_text, item)
                else:
                    safe[safe_key] = self._safe_value(item, box)
            return safe
        if isinstance(value, (list, tuple)):
            return [self._safe_value(item, box) for item in value]
        return value
