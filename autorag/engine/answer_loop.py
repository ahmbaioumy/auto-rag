"""Model-led answer loop (LOOP-SPEC 1-9, PLAN-V3 e): the model thinks, picks a read-only tool, reads the result, decides whether it
needs more, then writes its answer with references to result cells; code writes every figure.

Bounds (settings, never in code): steps = `answer.max_llm_calls_per_question`, time = `conversation.max_answer_sec`, database reads =
`answer.max_queries_per_question`. Every step is one JSON object checked against the tool schema; one repair message for a bad step;
the same tool call twice stops the loop; a reached limit gives an honest message plus the figures found so far.

`finish` (LOOP-SPEC 2-4, 6): a digit or number word outside a reference, an unknown reference, or a claim word the referenced cells
do not support sends the draft back once with the reason; the second failure gives the plain table of cells. The existing verifier
then checks every written figure against its own cell and the prose against no cell (LOOP-SPEC 8); release goes through the same
recheck, rights check and policy-gate release as the fixed path, never cached, audited by the engine's own record.

Thinking (LOOP-SPEC 9, OWN-26): interface only for now (`ThinkingPolicy`, `LoopResult.thoughts`). Thoughts never reach the answer
text, an export, the cache or the audit; they are dropped when they hold a hidden name or a masked value.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Protocol, Sequence

from autorag.engine import answer_engine as ae
from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import knowledge_model as km
from autorag.engine import language
from autorag.engine import loop_tools as lt
from autorag.engine import policy_gate as pg
from autorag.engine.config import get_message
from autorag.engine.stop_errors import ModelAdapterError, ModelStoppedError

KIND = "loop"
FINISH = "finish"
_SEARCH = "search_documents"
_STEP_ORDER = ("thought", "tool", "args")  # the order the model writes them in: think, choose, fill
_STEP_KEYS = frozenset(_STEP_ORDER)
_PROMPT_KEY = "loop_system_prompt"
_SCHEMA_NAME = "loop_step"
_LOOP_RETRY_LIMIT = 1
MSG_NUMBER, MSG_LIMIT, MSG_STOPPED, MSG_UNKNOWN_REF = "MSG-LOOP-01", "MSG-LOOP-02", "MSG-LOOP-03", "MSG-LOOP-04"
MSG_CLAIM, MSG_NO_DOCS, MSG_BAD_STEP, MSG_TABLE = "MSG-LOOP-05", "MSG-LOOP-06", "MSG-LOOP-07", "MSG-LOOP-08"
MSG_PERIODS, MSG_NEWEST, MSG_ALL_ASSUMED = "MSG-LOOP-14", "MSG-LOOP-15", "MSG-LOOP-16"
MSG_LIMIT_NONE, MSG_STOPPED_NONE, MSG_TABLE_NONE = "MSG-LOOP-20", "MSG-LOOP-21", "MSG-LOOP-22"  # never a heading without figures
WHY_FIELDS, WHY_UNKNOWN_TOOL = "fields", "unknown_tool"
WHY_ARGS_NOT_JSON, WHY_ARGS_NOT_OBJECT = "args_not_json", "args_not_object"
WHY_ARGS_KEYS, WHY_ARGS_TYPES = "args_keys", "args_types"
CLAIM_ALL_SCOPE, CLAIM_MEASURE, CLAIM_GROUP = "all_scope", "measure", "group"
CLAIM_TWO_DIRECTIONS, CLAIM_DIRECTION = "two_directions", "direction"
CLAIM_EXTREME, CLAIM_CITATION, CLAIM_CAUSE = "extreme", "citation", "cause"
_ROW_LIMITED = "MSG-SEM-16"
_REF = re.compile(r"\{(r\d+\.\d+)\}")
_BRACES = re.compile(r"[{}]")
_LIMIT_STEPS, _LIMIT_TIME, _LIMIT_QUERIES = "answer.max_llm_calls_per_question", "conversation.max_answer_sec", \
    "answer.max_queries_per_question"
_LIMIT_THOUGHT = "answer.max_thought_chars"
_LEN_STEP, _LEN_THINKING, _LEN_FINAL = "answer.max_tokens_per_step", "answer.max_tokens_per_thinking_step", \
    "answer.max_tokens_final_text"
REASONING_OFF, REASONING_LOW = "off", "low"  # None = the server's default
_TEMPLATE_ARGS = {REASONING_OFF: {"enable_thinking": False}, REASONING_LOW: {"reasoning_effort": REASONING_LOW}}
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
    FINISH: ({"text": _STR}, {}),
}


def _arg_schema(name: str, kind: type) -> dict[str, Any]:
    if kind is _LIST:
        return {"type": "array", "items": _object({"dimension": {"type": "string"}, "member": {"type": "string"}},
                                                  ("dimension", "member"))}
    if name == "unit":
        return {"type": "string", "enum": [lt.DAY, lt.WEEK, lt.MONTH]}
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

    def __init__(self, adapter: Any, *, reasoning: str | None = None, trace: list[dict[str, Any]] | None = None) -> None:
        self._adapter = adapter
        self._trace = trace  # measuring runs on invented data only
        self._template_args = _TEMPLATE_ARGS.get(reasoning or "")
        self.thinks = reasoning != REASONING_OFF

    def next_step(self, system: str, transcript: str, *, deadline: float | None,
                  schema: Mapping[str, Any] | None = None, max_tokens: int | None = None) -> Mapping[str, Any]:
        result = self._adapter.complete_json(
            transcript, set(_STEP_KEYS), system_prompt=system, schema_name=_SCHEMA_NAME, deadline=deadline,
            call_timeout_sec=None if deadline is None else max(0.0, deadline - time.monotonic()),
            retry_note=lambda why: _message(MSG_BAD_STEP, why=why), retry_limit=_LOOP_RETRY_LIMIT, schema=schema,
            max_tokens=max_tokens, template_args=self._template_args,
            trace=self._trace)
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

    @classmethod
    def from_config(cls, config: Any) -> "LoopSettings":
        return cls(int(config.get(_LIMIT_STEPS)), float(config.get(_LIMIT_TIME)), int(config.get(_LIMIT_QUERIES)))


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
    return tool, raw


def _message(message_id: str, **fields: str) -> str:
    try:
        return get_message(message_id, **fields)
    except Exception:  # an id the kit does not carry yet: the id and its fields, never a text written in code
        return " ".join([message_id, *(f"{k}={v}" for k, v in fields.items())])


def _has(words: Sequence[str], text: str) -> list[tuple[int, int]]:
    return language.phrase_spans(text, words)


class AnswerLoop:
    """Runs one question on an existing `AnswerEngine` (the same gate, connector, release, audit, entrypoint and catalogue)."""

    def __init__(self, engine: ae.AnswerEngine, model: LoopModel, *, system_prompt: str | None = None,
                 clock: Callable[[], float] = time.monotonic, thinking: ThinkingPolicy | None = None) -> None:
        self.e, self.model, self._clock = engine, model, clock
        self._system = system_prompt if system_prompt is not None else engine._service.load_prompt(_PROMPT_KEY)  # noqa: SLF001
        self.thinking = thinking
        self._settings = av.VerifierSettings.from_config(engine._config)  # noqa: SLF001
        language.loop_words()  # start check: the claim word lists must be there

    # ---- entry ------------------------------------------------------------------------------------------------------------

    def answer(self, question: str, principal_id: str, *, thinking: str | None = None) -> LoopResult:
        engine = self.e
        call = ae._Call()  # noqa: SLF001 - the engine's own per-answer record for its audit row
        result = LoopResult(ae.Answer(KIND))
        try:
            try:
                engine._egress.ensure_healthy()  # noqa: SLF001
                try:
                    result = self._on_generation(question, principal_id, thinking)
                except ae._Stop as stop:  # noqa: SLF001
                    result = LoopResult(stop.answer)
                result = replace(result, answer=engine._worded(result.answer))  # noqa: SLF001
            except Exception as error:
                engine._record_failure(principal_id, error, call)  # noqa: SLF001
                raise
            engine._record(principal_id, result.answer, call)  # noqa: SLF001 - thoughts are never part of the record
            return result
        finally:
            engine._tls.catalogue = None  # noqa: SLF001

    def _on_generation(self, question: str, principal_id: str, thinking: str | None) -> LoopResult:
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
        handoff = engine._prepare(keyed, principal_id, (cat.source_id,) if cat.source_id else ())  # noqa: SLF001
        if engine._catalogue_for is not None and handoff.pin.generation != generation:  # noqa: SLF001
            raise ae._Stop(ae.Answer(KIND, message_id=pg.MSG_CHANGED))  # noqa: SLF001 - never answer from another generation
        if not handoff.authorization.allowed:
            raise ae._Stop(ae.Answer(KIND, message_id=pg.MSG_DENIED))  # noqa: SLF001 - identity set by the server, refused before any read
        stale = engine._stale(handoff)  # noqa: SLF001
        if stale is not None:
            raise ae._Stop(ae.Answer(KIND, message_id=stale))  # noqa: SLF001
        members = tuple(cat.member_reader(principal_id)) if cat.member_reader is not None else tuple(cat.members)
        session = lt.ToolSession(engine=engine, principal_id=principal_id, handoff=handoff, today=session_today,
                                 week_start=lt.session_week_start(engine), max_queries=LoopSettings.from_config(engine._config).max_queries,  # noqa: SLF001
                                 members=members)
        box = lt.Toolbox(session)
        level = self.thinking.effective(thinking) if self.thinking is not None else ""
        out, steps, thoughts = self._loop(question, box)
        out = self._release(out, handoff, session)
        return LoopResult(out, thoughts=self._thoughts(thoughts), thinking_level=level, steps=steps,
                          cells=tuple(session.cells.values()))

    # ---- the loop ---------------------------------------------------------------------------------------------------------

    def _loop(self, question: str, box: lt.Toolbox) -> tuple[ae.Answer, int, list[str]]:
        settings = LoopSettings.from_config(self.e._config)  # noqa: SLF001
        started = self._clock()
        transcript: list[dict[str, Any]] = [{"question": question}]
        seen: set[str] = set()
        thoughts: list[str] = []
        repair_available = bounce_available = reminder_available = True
        steps = 0
        limits = StepLimits.from_config(self.e._config)  # noqa: SLF001
        names = [t for t in box.tools if t != _SEARCH or box.has_documents()] + [FINISH]
        schema = step_schema(names, limits.max_thought_chars)
        while steps < settings.max_steps:
            remaining = settings.max_seconds - (self._clock() - started)
            if remaining <= 0:
                return self._limit(box, _LIMIT_TIME), steps, thoughts
            steps += 1
            try:
                reply = self.model.next_step(self._system, lt.dumps(transcript), deadline=self._clock() + remaining,
                                             schema=schema,
                                             max_tokens=limits.tokens(getattr(self.model, "thinks", False),
                                                                      bool(box.s.cells or box.s.passages)))
            except ModelStoppedError:
                return self._limit(box, _LIMIT_TIME), steps, thoughts
            except ModelAdapterError:  # the client already repeated once: refuse, no further call and no half answer
                return self._refused(box), steps, thoughts
            if isinstance(reply, Mapping) and isinstance(reply.get("thought"), str):
                thoughts.append(reply["thought"])
            try:
                tool, args = parse_step(reply)
            except StepError as error:
                if not repair_available:
                    return self._stopped(box), steps, thoughts
                repair_available = False
                transcript.append({"error": _message(MSG_BAD_STEP, why=error.why)})
                continue
            key = lt.dumps([tool, args])
            if key in seen:
                return self._stopped(box), steps, thoughts  # the same call twice: stop on repetition
            seen.add(key)
            transcript.append({"step": {"tool": tool, "args": args}})
            if tool == FINISH:
                try:
                    if reminder_available and self._needs_documents(question, box):
                        reminder_available = False
                        raise _Remind(_message(MSG_NO_DOCS))
                    return self._finish(args["text"], box), steps, thoughts
                except _Bounce as bounce:
                    if not isinstance(bounce, _Remind):
                        if not bounce_available:
                            return self._table(box), steps, thoughts
                        bounce_available = False
                    seen.discard(key)  # a corrected draft may repeat the same text only once more (then stopped as repetition)
                    transcript.append({"error": bounce.text})
                    continue
            try:
                transcript.append({"result": box.run(tool, args)})
            except lt.ToolError as error:
                transcript.append({"error": error.text})
            except lt.BudgetSpent:
                return self._limit(box, _LIMIT_QUERIES), steps, thoughts
        return self._limit(box, _LIMIT_STEPS), steps, thoughts

    def _needs_documents(self, question: str, box: lt.Toolbox) -> bool:
        """LOOP-SPEC 6: a question that asks for a reason, documents connected, none searched yet."""
        return bool(_has(language.loop_words().cause_question, question)) and not box.s.searched and box.has_documents()

    # ---- honest endings ---------------------------------------------------------------------------------------------------

    def _lines(self, box: lt.Toolbox) -> list[str]:
        """Every cell found so far as code writes it, each checked by the existing verifier (a failing cell is left out)."""
        return [c.statement(self._settings) for c in box.s.cells.values() if self._cell_ok(c, box)]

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

    def _finish(self, text: str, box: lt.Toolbox) -> ae.Answer:
        cells = box.s.cells
        refs = _REF.findall(text)
        unknown = next((r for r in refs if r not in cells), None)
        if unknown is not None:
            raise _Bounce(_message(MSG_UNKNOWN_REF, ref=unknown))
        if _BRACES.search(_REF.sub(" ", text)):
            raise _Bounce(_message(MSG_UNKNOWN_REF, ref=_BRACES.sub("", _REF.sub(" ", text)).strip()[: language.load().max_length]))
        names = self._names(box)
        prose = self._blank(text, names)
        for passage in box.s.passages:  # a citation of a searched passage is no figure ("[D-1]")
            prose = prose.replace(f"[{passage}]", " ")
        if re.search(r"\d", prose) or any(ch.isnumeric() for ch in prose) or av._patterns().number_words.search(prose):  # noqa: SLF001
            raise _Bounce(_message(MSG_NUMBER))
        cited: set[str] = set()
        for sentence in av._SENTENCE.split(text):  # noqa: SLF001 - the verifier's own sentence split
            if sentence.strip():
                cited |= self._sentence_ok(sentence, box)
        used = [cells[r] for r in dict.fromkeys(refs)]
        rendered = _REF.sub(lambda m: cells[m.group(1)].statement(self._settings), text)
        for cell in used:  # SECOND CHECK (LOOP-SPEC 8): every written figure against its own cell
            if not self._cell_ok(cell, box):
                return self._table(box)
        rest = prose
        check = av.verify(rest, [], settings=self._settings, sensitive=self.e._sensitive,  # noqa: SLF001
                          restricted_values=box.cat.hidden_names, known_values=(), clock=self.e._clock)  # noqa: SLF001
        if not check.ok:
            raise _Bounce(_message(MSG_CLAIM, sentence=self.e._clean(rest.strip())[: language.load().max_length],  # noqa: SLF001
                                   why=str(check.reason)))
        return self._data_answer(box, rendered, used, cited=sorted(cited))

    def _names(self, box: lt.Toolbox) -> list[str]:
        """Member names and measure names the model may write (their own digits are no figure)."""
        members = {v for _, v in box.s.members} | {v for c in box.s.cells.values() for _, v in c.filters}
        labels = {c.label for c in box.s.cells.values()} | {m.name for m in box.cat.metrics if m.name}
        return sorted(members | labels, key=len, reverse=True)

    @staticmethod
    def _blank(text: str, names: Sequence[str]) -> str:
        blanked = _REF.sub(" ", text)
        return language.blank(blanked, language.phrase_spans(blanked, names))

    def _sentence_ok(self, sentence: str, box: lt.Toolbox) -> set[str]:
        """LOOP-SPEC 3: the claim words of one sentence against the cells it refers to. Returns the passage ids it cites."""
        words = language.loop_words()
        cells = [box.s.cells[r] for r in dict.fromkeys(_REF.findall(sentence))]
        bare = _REF.sub(" ", sentence)

        def no(why: str) -> _Bounce:
            return _Bounce(_message(MSG_CLAIM, sentence=self.e._clean(bare.strip())[: language.load().max_length], why=why))  # noqa: SLF001

        if _has(language.load().all_scope_words, bare) and (not cells or any(c.filters for c in cells)):
            raise no(CLAIM_ALL_SCOPE)
        for metric in box.cat.metrics:  # a measure named in the sentence must be the measure of a referenced figure
            if _has([metric.name, *metric.aliases], bare) and not any(c.measure_id == metric.metric_id for c in cells):
                    raise no(CLAIM_MEASURE)
        named = {v for _, v in box.s.members} | {v for c in box.s.cells.values() for _, v in c.filters}
        for member in named:
            if _has([member], bare) and not any(member in dict(c.filters).values() for c in cells):
                raise no(CLAIM_GROUP)
        up, down = bool(_has(words.increase, bare)), bool(_has(words.decrease, bare))
        if up and down:
            raise no(CLAIM_TWO_DIRECTIONS)
        if up or down:
            sign = self._direction(cells)
            if sign is None or sign == 0 or (sign > 0) != up:
                raise no(CLAIM_DIRECTION)
        high, low = bool(_has(words.highest, bare)), bool(_has(words.lowest, bare))
        if high or low:
            if high and low or not self._extreme(cells, box, high):
                raise no(CLAIM_EXTREME)
        cited = {m for m in av._MARKER.findall(bare) if m in box.s.passages}  # noqa: SLF001
        if av._MARKER.findall(bare) and len(cited) != len(set(av._MARKER.findall(bare))):  # noqa: SLF001
            raise no(CLAIM_CITATION)
        if _has(words.cause_claim, bare) and not cited:
            raise no(CLAIM_CAUSE)
        return cited

    @staticmethod
    def _direction(cells: Sequence[lt.Cell]) -> int | None:
        """+1 / -1 / 0 from a difference cell, or from two value cells of one measure (same filters: later minus earlier period;
        same period: first minus second reference). None = not checkable."""
        diffs = [c for c in cells if c.kind == lt.KIND_DIFFERENCE]
        if diffs:
            signs = {(lt.as_decimal(c.raw) > 0) - (lt.as_decimal(c.raw) < 0) if c.state == lt.VALUE else None for c in diffs}
            return signs.pop() if len(signs) == 1 else None
        values = [c for c in cells if c.kind == lt.KIND_VALUE]
        if len(values) != 2 or any(c.state != lt.VALUE for c in values) or values[0].measure_id != values[1].measure_id:
            return None
        first, second = values
        if first.filters == second.filters and first.period.bounds and second.period.bounds and first.period != second.period:
            earlier, later = sorted(values, key=lambda c: c.period.start)
            if earlier.period.end > later.period.start:
                return None  # overlapping periods prove no direction
            delta = lt.as_decimal(later.raw) - lt.as_decimal(earlier.raw)
        elif first.period == second.period and first.filters != second.filters:
            delta = lt.as_decimal(first.raw) - lt.as_decimal(second.raw)
        else:
            return None
        return (delta > 0) - (delta < 0)

    @staticmethod
    def _extreme(cells: Sequence[lt.Cell], box: lt.Toolbox, high: bool) -> bool:
        """Every referenced value cell is the largest (smallest) value of its own breakdown or trend group."""
        values = [c for c in cells if c.kind == lt.KIND_VALUE]
        if not values:
            return False
        for cell in values:
            if cell.state != lt.VALUE or not cell.group:
                return False
            group = [lt.as_decimal(c.raw) for c in box.s.cells.values()
                     if c.group == cell.group and c.kind == lt.KIND_VALUE and c.state == lt.VALUE]
            target = max(group) if high else min(group)
            if lt.as_decimal(cell.raw) != target or sum(1 for v in group if v == target) != 1:
                return False
        return True

    def _cell_ok(self, cell: lt.Cell, box: lt.Toolbox) -> bool:
        """The existing verifier on one written figure and its own claim (masked values are shown as released, not checked)."""
        if cell.state == lt.MASKED:
            return True
        known = tuple({v for _, v in box.s.members} | {v for c in box.s.cells.values() for _, v in c.filters})
        check = av.verify(cell.core(self._settings), [cell.claim()], settings=self._settings, sensitive=self.e._sensitive,  # noqa: SLF001
                          restricted_values=box.cat.hidden_names, known_values=known, clock=self.e._clock)  # noqa: SLF001
        return check.ok

    # ---- the answer and its release ---------------------------------------------------------------------------------------

    def _data_answer(self, box: lt.Toolbox, text: str, used: Sequence[lt.Cell], *, cited: Sequence[str] = (),
                     message_id: str | None = None, message: str = "") -> ae.Answer:
        lines: list[str] = []
        periods = list(dict.fromkeys([c.period.text() for c in used] + [c.compare.text() for c in used if c.compare]))
        if periods:
            lines.append(_message(MSG_PERIODS, periods="; ".join(periods), today=box.s.today.isoformat()))
        for label, day in dict.fromkeys((c.label, c.newest) for c in used if c.newest):
            lines.append(_message(MSG_NEWEST, measure=label, day=day))
        if used and not any(c.filters for c in used):
            lines.append(_message(MSG_ALL_ASSUMED))  # LOOP-SPEC 7: no group named = all, stated as an assumption
        lines += list(dict.fromkeys(box.s.notes))
        if used and self._row_limited(box, used):
            lines.append(_message(_ROW_LIMITED))
        evidence = tuple(dict.fromkeys([*cited, *(c.certificate for c in used if c.certificate)]))
        return ae.Answer(KIND, text=text, message_id=message_id, message=message, evidence=evidence, scope=" ".join(lines),
                         row_limited=self._row_limited(box, used) if used else False)

    def _row_limited(self, box: lt.Toolbox, used: Sequence[lt.Cell]) -> bool:
        tables = {m.table for m in box.cat.model.measures}
        return any(not pg.lets_every_row(box._row_filter(t)) for t in tables)  # noqa: SLF001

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
                raise ae._Stop(ae.Answer(KIND, message_id=pg.MSG_DENIED))  # noqa: SLF001
            released = pg.release(engine._gate, engine._cache, handoff, resources, out, latest=True, latest_bypasses=True,  # noqa: SLF001
                                  cache_response=False)
            if released.message_id is not None:
                raise ae._Stop(ae.Answer(KIND, message_id=released.message_id))  # noqa: SLF001
            out = released.response
        engine._egress.ensure_healthy()  # noqa: SLF001
        hidden = session.engine._catalogue.hidden_names  # noqa: SLF001
        return replace(out, text=engine._gate.mask_output(out.text, hidden_names=hidden), resources=resources)  # noqa: SLF001

    def _thoughts(self, thoughts: Sequence[str]) -> str:
        """LOOP-SPEC 9: the model's own notes for the fold-out, or "" when hidden by the admin, absent, or holding a hidden name or
        a value the masking would change (then the fold-out is left out, the answer stays)."""
        if self.thinking is None or not self.thinking.show_thoughts:
            return ""
        text = "\n".join(t for t in thoughts if t.strip())
        if not text:
            return ""
        hidden = self.e._catalogue.hidden_names  # noqa: SLF001
        if km.find_restricted(text, hidden) or self.e._gate.mask_output(text, hidden_names=hidden) != text:  # noqa: SLF001
            return ""
        return text
